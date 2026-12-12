#!/usr/bin/env python3
"""
ReelValue — Hollywood Box Office TMDB Data Pipeline
Fetches top Hollywood films from The Movie Database (TMDB) API, calculates
inflation-adjusted box office collections in 2026 USD using official U.S. BLS
CPI-U annual averages (1914–2026), and writes data/movies.json for the website.

Usage:
    export TMDB_API_KEY="your_free_tmdb_api_key"
    python scripts/fetch_movies.py --limit 1000
"""

import argparse
import json
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

import requests

TMDB_BASE_URL = "https://api.themoviedb.org/3"
TARGET_YEAR = 2026

# Official U.S. BLS CPI-U Annual Average Index (1914-2025) & Sept 2026 BLS Index (336.940)
CPI_BY_YEAR: Dict[int, float] = {
    1914: 10.0, 1915: 10.1, 1916: 10.9, 1917: 12.8, 1918: 15.0, 1919: 17.3,
    1920: 20.0, 1921: 17.9, 1922: 16.8, 1923: 17.1, 1924: 17.1, 1925: 17.5,
    1926: 17.7, 1927: 17.4, 1928: 17.2, 1929: 17.2, 1930: 16.7, 1931: 15.2,
    1932: 13.6, 1933: 12.9, 1934: 13.4, 1935: 13.7, 1936: 13.9, 1937: 14.4,
    1938: 14.1, 1939: 13.9, 1940: 14.0, 1941: 14.7, 1942: 16.3, 1943: 17.3,
    1944: 17.6, 1945: 18.0, 1946: 19.5, 1947: 22.3, 1948: 24.0, 1949: 23.8,
    1950: 24.1, 1951: 26.0, 1952: 26.6, 1953: 26.8, 1954: 26.9, 1955: 26.8,
    1956: 27.2, 1957: 28.1, 1958: 28.9, 1959: 29.2, 1960: 29.6, 1961: 29.9,
    1962: 30.3, 1963: 30.6, 1964: 31.0, 1965: 31.5, 1966: 32.5, 1967: 33.4,
    1968: 34.8, 1969: 36.7, 1970: 38.8, 1971: 40.5, 1972: 41.8, 1973: 44.4,
    1974: 49.3, 1975: 53.8, 1976: 56.9, 1977: 60.6, 1978: 65.2, 1979: 72.6,
    1980: 82.4, 1981: 90.9, 1982: 96.5, 1983: 99.6, 1984: 103.9, 1985: 107.6,
    1986: 109.6, 1987: 113.6, 1988: 118.3, 1989: 124.0, 1990: 130.7, 1991: 136.2,
    1992: 140.3, 1993: 144.5, 1994: 148.2, 1995: 152.4, 1996: 156.9, 1997: 160.5,
    1998: 163.0, 1999: 166.6, 2000: 172.2, 2001: 177.1, 2002: 179.9, 2003: 184.0,
    2004: 188.9, 2005: 195.3, 2006: 201.6, 2007: 207.3, 2008: 215.3, 2009: 214.5,
    2010: 218.1, 2011: 224.9, 2012: 229.6, 2013: 233.0, 2014: 236.7, 2015: 237.0,
    2016: 240.0, 2017: 245.1, 2018: 251.1, 2019: 255.7, 2020: 258.8, 2021: 271.0,
    2022: 292.7, 2023: 304.7, 2024: 313.689, 2025: 321.943, 2026: 336.940,
}

# Map TMDB primary genre names to ReelValue's clean filter categories
GENRE_NORMALIZATION = {
    "Science Fiction": "Sci-Fi",
    "Action": "Action",
    "Adventure": "Action",
    "Drama": "Drama",
    "History": "Drama",
    "War": "Drama",
    "Romance": "Drama",
    "Animation": "Animation",
    "Family": "Animation",
    "Comedy": "Comedy",
    "Fantasy": "Fantasy",
    "Music": "Musical",
    "Thriller": "Thriller",
    "Horror": "Thriller",
    "Crime": "Thriller",
    "Mystery": "Thriller",
}


def compute_adjusted_usd(nominal: int, release_year: int, target_year: int = TARGET_YEAR) -> float:
    cpi_rel = CPI_BY_YEAR.get(release_year)
    cpi_tgt = CPI_BY_YEAR[target_year]
    if not cpi_rel or cpi_rel <= 0:
        return float(nominal)
    return nominal * (cpi_tgt / cpi_rel)


def slugify(title: str, year: int) -> str:
    clean = "".join(ch.lower() if ch.isalnum() else "-" for ch in title)
    clean = "-".join(part for part in clean.split("-") if part)
    return f"{clean}-{year}"


def tmdb_get(session: requests.Session, path: str, api_key: str, params: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    req_params = dict(params or {})
    req_params["api_key"] = api_key
    url = f"{TMDB_BASE_URL}{path}"
    for attempt in range(4):
        resp = session.get(url, params=req_params, timeout=20)
        if resp.status_code == 429:
            retry_after = float(resp.headers.get("Retry-After", 1.5))
            time.sleep(retry_after)
            continue
        resp.raise_for_status()
        return resp.json()
    raise RuntimeError(f"TMDB rate limit exceeded for {path}")


def fetch_hollywood_movies(api_key: str, limit: int = 1000, min_revenue: int = 10_000_000) -> List[Dict[str, Any]]:
    session = requests.Session()
    collected_ids: List[int] = []
    seen: set = set()

    # Pull top grossing English-language / US-origin movies (20 results per page)
    # Note: TMDB Discover caps at 500 pages (10,000 results).
    max_pages = min(500, (limit // 20) + 10)
    print(f"Discovering top Hollywood movies (target: {limit})...")

    for page in range(1, max_pages + 1):
        data = tmdb_get(
            session,
            "/discover/movie",
            api_key,
            params={
                "with_original_language": "en",
                "with_origin_country": "US",
                "sort_by": "revenue.desc",
                "include_adult": "false",
                "include_video": "false",
                "page": page,
            },
        )
        results = data.get("results", [])
        if not results:
            break
        for item in results:
            mid = item.get("id")
            if mid and mid not in seen:
                seen.add(mid)
                collected_ids.append(mid)
        if len(collected_ids) >= int(limit * 1.15):
            break
        time.sleep(0.08)

    movies: List[Dict[str, Any]] = []
    print(f"Fetching box office details for {len(collected_ids)} candidate films...")

    for idx, mid in enumerate(collected_ids, start=1):
        if len(movies) >= limit:
            break
        try:
            detail = tmdb_get(session, f"/movie/{mid}", api_key)
        except Exception as exc:
            print(f"  [warn] Skipping movie id={mid}: {exc}", file=sys.stderr)
            continue

        revenue = int(detail.get("revenue") or 0)
        release_date = detail.get("release_date") or ""
        if revenue < min_revenue or len(release_date) < 4:
            continue

        try:
            year = int(release_date[:4])
        except ValueError:
            continue
        if year not in CPI_BY_YEAR:
            continue

        raw_genres = [g.get("name", "") for g in detail.get("genres", [])]
        primary_genre = "Drama"
        for g in raw_genres:
            if g in GENRE_NORMALIZATION:
                primary_genre = GENRE_NORMALIZATION[g]
                break

        budget = int(detail.get("budget") or 0)
        adjusted = compute_adjusted_usd(revenue, year, TARGET_YEAR)
        mult = CPI_BY_YEAR[TARGET_YEAR] / CPI_BY_YEAR[year]

        movies.append({
            "id": slugify(detail.get("title", f"movie-{mid}"), year),
            "tmdbId": mid,
            "title": detail.get("title", "Untitled"),
            "year": year,
            "genre": primary_genre,
            "nominal": revenue,
            "budget": budget if budget > 0 else None,
            "poster": detail.get("poster_path"),
            "wiki2025Benchmark": None,
            "note": f"TMDB worldwide theatrical revenue ({release_date}). CPI-U multiplier: {mult:.2f}x.",
            "adjusted2026": round(adjusted),
        })

        if idx % 100 == 0:
            print(f"  Processed {idx}/{len(collected_ids)} candidates ({len(movies)} saved)...")
        time.sleep(0.06)

    movies.sort(key=lambda m: m["adjusted2026"], reverse=True)
    return movies


def write_sitemap(output_path: Path, site_url: str) -> None:
    base = site_url.rstrip("/")
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    xml = f"""<?xml version="1.0" encoding="UTF-8"?>
<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
  <url>
    <loc>{base}/</loc>
    <lastmod>{today}</lastmod>
    <changefreq>weekly</changefreq>
    <priority>1.0</priority>
  </url>
</urlset>
"""
    output_path.write_text(xml, encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description="Fetch Hollywood box office data from TMDB and adjust for U.S. CPI-U inflation.")
    parser.add_argument("--api-key", default=os.environ.get("TMDB_API_KEY", ""), help="TMDB v3 API key (or set TMDB_API_KEY env var)")
    parser.add_argument("--limit", type=int, default=1000, help="Number of Hollywood movies to fetch (default: 1000)")
    parser.add_argument("--min-revenue", type=int, default=10_000_000, help="Minimum nominal box office USD (default: 10,000,000)")
    parser.add_argument("--output", default="data/movies.json", help="Output JSON file path")
    parser.add_argument("--site-url", default="", help="Optional live website URL to refresh sitemap.xml")
    args = parser.parse_args()

    if not args.api_key:
        print("Error: TMDB_API_KEY is not set. Pass --api-key or set the TMDB_API_KEY environment variable.", file=sys.stderr)
        return 1

    movies = fetch_hollywood_movies(args.api_key, limit=args.limit, min_revenue=args.min_revenue)

    out_path = Path(args.output)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "updated_at": datetime.now(timezone.utc).isoformat(),
        "target_year": TARGET_YEAR,
        "cpi_baseline": CPI_BY_YEAR[TARGET_YEAR],
        "count": len(movies),
        "movies": movies,
    }
    out_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    print(f"Done! Wrote {len(movies)} Hollywood movies to {out_path}")

    if args.site_url:
        write_sitemap(Path("sitemap.xml"), args.site_url)
        print("Updated sitemap.xml")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
