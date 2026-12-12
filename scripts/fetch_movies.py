#!/usr/bin/env python3
"""
ReelValue — Zero-API-Key Hollywood Box Office Pipeline (Wikidata CC0 + U.S. BLS CPI-U)
Fetches 1,000+ Hollywood films directly from Wikidata's public SPARQL endpoint
(CC0 Public Domain, no API key required), calculates inflation-adjusted box office
collections in 2026 USD using official U.S. BLS CPI-U data (1914–2026), and writes
data/movies.json for the website.

Usage:
    python scripts/fetch_movies.py --limit 1000 --output data/movies.json
"""

import argparse
import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import requests

WIKIDATA_SPARQL_URL = "https://query.wikidata.org/sparql"
USER_AGENT = "ReelValueBot/1.0 (https://r-daev.github.io/reelvalue/; educational box office tracker)"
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

# Era chunks keep each Wikidata SPARQL query fast and well under timeout limits
ERA_CHUNKS: List[Tuple[int, int, int]] = [
    (1914, 1979, 250),
    (1980, 1994, 250),
    (1995, 2004, 250),
    (2005, 2014, 300),
    (2015, 2026, 350),
]


def compute_adjusted_usd(nominal: float, release_year: int, target_year: int = TARGET_YEAR) -> float:
    cpi_rel = CPI_BY_YEAR.get(release_year)
    cpi_tgt = CPI_BY_YEAR[target_year]
    if not cpi_rel or cpi_rel <= 0:
        return float(nominal)
    return float(nominal) * (cpi_tgt / cpi_rel)


def slugify(title: str, year: int) -> str:
    clean = "".join(ch.lower() if ch.isalnum() else "-" for ch in title)
    clean = "-".join(part for part in clean.split("-") if part)
    return f"{clean}-{year}"


def normalize_genre(raw_genre: str) -> str:
    g = (raw_genre or "").lower()
    if any(k in g for k in ("science fiction", "sci-fi", "cyberpunk", "space")):
        return "Sci-Fi"
    if any(k in g for k in ("animat", "family", "children")):
        return "Animation"
    if any(k in g for k in ("superhero", "action", "adventure", "martial", "spy")):
        return "Action"
    if any(k in g for k in ("comedy", "satire", "parody")):
        return "Comedy"
    if any(k in g for k in ("fantasy", "fairy", "magic")):
        return "Fantasy"
    if any(k in g for k in ("musical", "music")):
        return "Musical"
    if any(k in g for k in ("thriller", "horror", "crime", "mystery", "noir")):
        return "Thriller"
    return "Drama"


def build_sparql_query(start_year: int, end_year: int, min_revenue: int, chunk_limit: int) -> str:
    return f"""
SELECT ?film ?filmLabel (MIN(YEAR(?date)) AS ?year) (MAX(?gross) AS ?boxOffice)
       (MAX(?cost) AS ?budget) (SAMPLE(?genreLabel) AS ?genre)
WHERE {{
  ?film wdt:P31 wd:Q11424 ;
        wdt:P495 wd:Q30 ;
        wdt:P577 ?date ;
        p:P2142/psv:P2142 ?grossNode .
  ?grossNode wikibase:quantityUnit wd:Q4917 ;
             wikibase:quantityAmount ?gross .
  FILTER(YEAR(?date) >= {start_year} && YEAR(?date) <= {end_year})
  FILTER(?gross >= {min_revenue} && ?gross <= 5000000000)
  OPTIONAL {{
    ?film p:P2130/psv:P2130 ?costNode .
    ?costNode wikibase:quantityUnit wd:Q4917 ;
              wikibase:quantityAmount ?cost .
  }}
  OPTIONAL {{
    ?film wdt:P136 ?genreItem .
    ?genreItem rdfs:label ?genreLabel .
    FILTER(LANG(?genreLabel) = "en")
  }}
  SERVICE wikibase:label {{ bd:serviceParam wikibase:language "en". }}
}}
GROUP BY ?film ?filmLabel
ORDER BY DESC(?boxOffice)
LIMIT {chunk_limit}
"""


def run_sparql(session: requests.Session, query: str) -> List[Dict[str, Any]]:
    headers = {
        "Accept": "application/sparql-results+json",
        "User-Agent": USER_AGENT,
    }
    for attempt in range(4):
        resp = session.get(WIKIDATA_SPARQL_URL, params={"query": query}, headers=headers, timeout=55)
        if resp.status_code in (429, 502, 503, 504):
            wait = 2.0 * (attempt + 1)
            print(f"  [retry] Wikidata returned {resp.status_code}, waiting {wait:.0f}s...", file=sys.stderr)
            time.sleep(wait)
            continue
        resp.raise_for_status()
        return resp.json().get("results", {}).get("bindings", [])
    raise RuntimeError("Wikidata SPARQL query failed after retries")


def parse_binding(row: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    title = row.get("filmLabel", {}).get("value", "").strip()
    if not title or (title.startswith("Q") and title[1:].isdigit()):
        return None

    try:
        year = int(float(row["year"]["value"]))
        nominal = int(round(float(row["boxOffice"]["value"])))
    except (KeyError, ValueError, TypeError):
        return None

    if year not in CPI_BY_YEAR or nominal <= 0:
        return None

    budget: Optional[int] = None
    if "budget" in row and row["budget"].get("value"):
        try:
            b_val = int(round(float(row["budget"]["value"])))
            if 10_000 <= b_val <= 1_000_000_000:
                budget = b_val
        except ValueError:
            budget = None

    genre = normalize_genre(row.get("genre", {}).get("value", ""))
    mult = CPI_BY_YEAR[TARGET_YEAR] / CPI_BY_YEAR[year]
    adjusted = compute_adjusted_usd(nominal, year, TARGET_YEAR)

    return {
        "id": slugify(title, year),
        "title": title,
        "year": year,
        "genre": genre,
        "nominal": nominal,
        "budget": budget,
        "wiki2025Benchmark": None,
        "note": f"Wikidata (CC0) box office record ({year}). BLS CPI-U multiplier: {mult:.2f}x.",
        "adjusted2026": round(adjusted),
    }


def fetch_hollywood_movies(limit: int = 1000, min_revenue: int = 10_000_000) -> List[Dict[str, Any]]:
    session = requests.Session()
    by_id: Dict[str, Dict[str, Any]] = {}

    for start_y, end_y, chunk_lim in ERA_CHUNKS:
        print(f"Querying Wikidata for {start_y}-{end_y} Hollywood films...")
        query = build_sparql_query(start_y, end_y, min_revenue, chunk_lim)
        try:
            rows = run_sparql(session, query)
        except Exception as exc:
            print(f"  [warn] Chunk {start_y}-{end_y} failed: {exc}", file=sys.stderr)
            continue

        added = 0
        for row in rows:
            movie = parse_binding(row)
            if not movie:
                continue
            mid = movie["id"]
            if mid not in by_id or movie["nominal"] > by_id[mid]["nominal"]:
                by_id[mid] = movie
                added += 1

        print(f"  Loaded {added} films from {start_y}-{end_y} (total unique: {len(by_id)})")
        time.sleep(1.5)

    movies = sorted(by_id.values(), key=lambda m: m["adjusted2026"], reverse=True)
    return movies[:limit]


def main() -> int:
    parser = argparse.ArgumentParser(description="Fetch Hollywood box office data from Wikidata (CC0, no API key) and adjust for U.S. CPI-U inflation.")
    parser.add_argument("--limit", type=int, default=1000, help="Maximum number of Hollywood movies to save (default: 1000)")
    parser.add_argument("--min-revenue", type=int, default=10_000_000, help="Minimum nominal box office USD (default: 10,000,000)")
    parser.add_argument("--output", default="data/movies.json", help="Output JSON file path")
    args = parser.parse_args()

    movies = fetch_hollywood_movies(limit=args.limit, min_revenue=args.min_revenue)
    if not movies:
        print("Error: No movies returned from Wikidata.", file=sys.stderr)
        return 1

    out_path = Path(args.output)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "updated_at": datetime.now(timezone.utc).isoformat(),
        "source": "Wikidata (CC0 Public Domain) + U.S. BLS CPI-U",
        "target_year": TARGET_YEAR,
        "cpi_baseline": CPI_BY_YEAR[TARGET_YEAR],
        "count": len(movies),
        "movies": movies,
    }
    out_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    print(f"Done! Wrote {len(movies)} Hollywood movies to {out_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
