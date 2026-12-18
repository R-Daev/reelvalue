#!/usr/bin/env python3
"""
ReelValue — Zero-API-Key Hollywood Box Office Pipeline (Wikidata CC0 + U.S. BLS CPI-U)
Fetches Hollywood films from Wikidata's public SPARQL endpoint (CC0 Public Domain,
no API key required), deduplicates re-releases by Wikidata Q-ID, merges verified
classic/benchmark records, calculates 2026 USD adjustments using U.S. BLS CPI-U
data (1914–2026), and writes data/movies.json.

Usage:
    python scripts/fetch_movies.py --limit 1000 --output data/movies.json
"""

import argparse
import json
import re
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
# Latest monthly CUUR0000SA0 values: Oct 2026 = 337.5, Nov 2026 = 336.0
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

# Smaller early chunks prevent 1960s-1970s nominal grosses from crowding out 1930s-1950s classics
# Tuple format: (start_year, end_year, chunk_limit, min_revenue_override)
ERA_CHUNKS: List[Tuple[int, int, int, Optional[int]]] = [
    (1914, 1949, 150, 2_000_000),
    (1950, 1969, 200, 5_000_000),
    (1970, 1979, 200, None),
    (1980, 1994, 250, None),
    (1995, 2004, 250, None),
    (2005, 2014, 300, None),
    (2015, 2026, 350, None),
]

# Confirmed Wikidata Q-IDs fetched directly as a safety net against chunk timeouts/ranking cutoffs
PRIORITY_QIDS: List[str] = ["Q2875", "Q24871", "Q44578", "Q17738", "Q6074"]

# Verified reference entries (Wikipedia/Wikidata) so major classics & 2025 multi-run benchmarks never disappear.
# Note: multi-decade lifetime grosses overstated by single-year CPI carry explicit notes + wiki2025Benchmark.
CURATED_CLASSICS: List[Dict[str, Any]] = [
    {
        "qid": "Q2875",
        "title": "Gone with the Wind",
        "aliases": ["gone with the wind"],
        "year": 1939,
        "genre": "Drama",
        "nominal": 402_352_579,
        "budget": 3_850_000,
        "wiki2025Benchmark": 4_561_000_000,
        "note": "Wikidata lifetime gross includes multi-decade theatrical reissues; Wikipedia/Guinness multi-run adjusted benchmark (2025 USD) adjusts each release era separately.",
    },
    {
        "qid": "Q24871",
        "title": "Avatar",
        "aliases": ["avatar"],
        "year": 2009,
        "genre": "Sci-Fi",
        "nominal": 2_923_710_708,
        "budget": None,
        "wiki2025Benchmark": 4_157_000_000,
        "note": "Worldwide gross includes original release and reissues (Wikipedia); wiki2025Benchmark adjusts each release run separately.",
    },
    {
        "qid": "Q44578",
        "title": "Titanic",
        "aliases": ["titanic"],
        "year": 1997,
        "genre": "Drama",
        "nominal": 2_257_906_828,
        "budget": None,
        "wiki2025Benchmark": 3_864_000_000,
        "note": "Worldwide lifetime gross including reissues (Wikipedia); wiki2025Benchmark adjusts each release run separately.",
    },
    {
        "qid": "Q17738",
        "title": "Star Wars",
        "aliases": ["star wars", "star wars: episode iv - a new hope", "star wars: episode iv – a new hope"],
        "year": 1977,
        "genre": "Sci-Fi",
        "nominal": 775_398_007,
        "budget": 11_000_000,
        "wiki2025Benchmark": 3_743_000_000,
        "note": "Worldwide lifetime gross including Special Edition and later reissues; wiki2025Benchmark adjusts each release era separately.",
    },
    {
        "qid": None,
        "title": "Avengers: Endgame",
        "aliases": ["avengers: endgame"],
        "year": 2019,
        "genre": "Action",
        "nominal": 2_942_767_760,
        "budget": 356_000_000,
        "wiki2025Benchmark": 3_443_000_000,
        "note": "Updated worldwide gross includes the 2026 re-release (Wikipedia). wiki2025Benchmark reflects the pre-2026 2025 USD benchmark.",
    },
    {
        "qid": None,
        "title": "The Sound of Music",
        "aliases": ["the sound of music"],
        "year": 1965,
        "genre": "Musical",
        "nominal": 287_800_000,
        "budget": 8_200_000,
        "wiki2025Benchmark": 3_138_000_000,
        "note": "Worldwide gross includes reissues (Wikipedia); wiki2025Benchmark reflects the multi-run 2025 USD benchmark.",
    },
    {
        "qid": None,
        "title": "E.T. the Extra-Terrestrial",
        "aliases": ["e.t. the extra-terrestrial", "e.t.: the extra-terrestrial"],
        "year": 1982,
        "genre": "Sci-Fi",
        "nominal": 797_307_407,
        "budget": 10_500_000,
        "wiki2025Benchmark": 3_065_000_000,
        "note": "Worldwide lifetime gross includes 1985, 2002, and later reissues; wiki2025Benchmark adjusts each release era separately.",
    },
    {
        "qid": None,
        "title": "The Ten Commandments",
        "aliases": ["the ten commandments"],
        "year": 1956,
        "genre": "Drama",
        "nominal": 122_700_000,
        "budget": 13_000_000,
        "wiki2025Benchmark": 2_898_000_000,
        "note": "Initial-release gross reported by Wikipedia; wiki2025Benchmark reflects the multi-run 2025 USD benchmark.",
    },
    {
        "qid": "Q6074",
        "title": "Star Wars: The Force Awakens",
        "aliases": ["star wars: the force awakens", "star wars: episode vii - the force awakens", "star wars: episode vii – the force awakens"],
        "year": 2015,
        "genre": "Sci-Fi",
        "nominal": 2_068_223_624,
        "budget": 245_000_000,
        "wiki2025Benchmark": None,
        "note": "Verified worldwide gross (Wikipedia/Wikidata).",
    },
    {
        "qid": None,
        "title": "Snow White and the Seven Dwarfs",
        "aliases": ["snow white and the seven dwarfs"],
        "year": 1937,
        "genre": "Animation",
        "nominal": 418_000_000,
        "budget": 1_488_423,
        "wiki2025Benchmark": None,
        "note": "Lifetime gross across original release and multiple theatrical reissues (1944–1993); single-year 1937 CPI multiplier overstates inflation-adjusted value.",
    },
    {
        "qid": None,
        "title": "Spider-Man: Brand New Day",
        "aliases": ["spider-man: brand new day"],
        "year": 2026,
        "genre": "Action",
        "nominal": 2_540_614_239,
        "budget": 225_000_000,
        "wiki2025Benchmark": None,
        "note": "2026 theatrical worldwide gross (Wikipedia; ongoing run as of Dec 2026).",
    },
]

# Metadata/benchmark patches applied to fetched Wikidata rows without overriding unverified nominal figures
BENCHMARK_PATCHES: Dict[Tuple[str, int], Dict[str, Any]] = {
    ("doctor zhivago", 1965): {
        "budget": 11_000_000,
        "wiki2025Benchmark": 2_747_000_000,
        "note_suffix": " Wikipedia/Guinness multi-run adjusted benchmark (2025 USD): $2.747B.",
    },
    ("jaws", 1975): {
        "wiki2025Benchmark": 2_710_000_000,
        "note_suffix": " Includes theatrical reissues (through 2025); wiki2025Benchmark adjusts each era separately.",
    },
    ("frankenstein", 1931): {
        "note_suffix": " Warning: commonly cited $12M Wikidata/Wikipedia figure reflects historical cumulative re-release totals rather than the initial 1931 release gross.",
    },
}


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


def normalize_title(title: str) -> str:
    t = (title or "").lower().replace("–", "-").replace("—", "-")
    t = re.sub(r"[^a-z0-9]+", " ", t).strip()
    return t


def extract_qid(entity_uri: str) -> Optional[str]:
    m = re.search(r"(Q\d+)$", entity_uri or "")
    return m.group(1) if m else None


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
SELECT ?film (SAMPLE(?titleLabel) AS ?filmLabel) (MIN(YEAR(?date)) AS ?year)
       (MAX(?gross) AS ?boxOffice) (MAX(?cost) AS ?budget) (SAMPLE(?genreLabel) AS ?genre)
WHERE {{
  ?film wdt:P31 wd:Q11424 ;
        wdt:P495 wd:Q30 ;
        rdfs:label ?titleLabel ;
        wdt:P577 ?date ;
        p:P2142 ?grossStmt .
  FILTER(LANG(?titleLabel) = "en")
  ?grossStmt wikibase:rank ?rank ;
             psv:P2142 ?grossNode .
  FILTER(?rank != wikibase:DeprecatedRank)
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
}}
GROUP BY ?film
ORDER BY DESC(?boxOffice)
LIMIT {chunk_limit}
"""


def build_priority_query(qids: List[str]) -> str:
    values = " ".join(f"wd:{q}" for q in qids)
    return f"""
SELECT ?film (SAMPLE(?titleLabel) AS ?filmLabel) (MIN(YEAR(?date)) AS ?year)
       (MAX(?gross) AS ?boxOffice) (MAX(?cost) AS ?budget) (SAMPLE(?genreLabel) AS ?genre)
WHERE {{
  VALUES ?film {{ {values} }}
  ?film rdfs:label ?titleLabel ;
        wdt:P577 ?date ;
        p:P2142 ?grossStmt .
  FILTER(LANG(?titleLabel) = "en")
  ?grossStmt wikibase:rank ?rank ;
             psv:P2142 ?grossNode .
  FILTER(?rank != wikibase:DeprecatedRank)
  ?grossNode wikibase:quantityUnit wd:Q4917 ;
             wikibase:quantityAmount ?gross .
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
}}
GROUP BY ?film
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
        "_qid": extract_qid(row.get("film", {}).get("value", "")),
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


def upsert_by_qid(store: Dict[str, Dict[str, Any]], movie: Dict[str, Any]) -> bool:
    """Keep the earliest release year when the same Wikidata film appears in multiple era chunks."""
    key = movie.get("_qid") or movie["id"]
    if key not in store:
        store[key] = movie
        return True

    existing = store[key]
    if movie["year"] < existing["year"]:
        best_nominal = max(movie["nominal"], existing["nominal"])
        movie["nominal"] = best_nominal
        movie["budget"] = movie["budget"] or existing["budget"]
        movie["id"] = slugify(movie["title"], movie["year"])
        mult = CPI_BY_YEAR[TARGET_YEAR] / CPI_BY_YEAR[movie["year"]]
        movie["adjusted2026"] = round(compute_adjusted_usd(best_nominal, movie["year"], TARGET_YEAR))
        movie["note"] = f"Wikidata (CC0) box office record ({movie['year']}). BLS CPI-U multiplier: {mult:.2f}x."
        store[key] = movie
        return False

    if movie["nominal"] > existing["nominal"]:
        existing["nominal"] = movie["nominal"]
        mult = CPI_BY_YEAR[TARGET_YEAR] / CPI_BY_YEAR[existing["year"]]
        existing["adjusted2026"] = round(compute_adjusted_usd(existing["nominal"], existing["year"], TARGET_YEAR))
        existing["note"] = f"Wikidata (CC0) box office record ({existing['year']}). BLS CPI-U multiplier: {mult:.2f}x."
    if not existing["budget"] and movie["budget"]:
        existing["budget"] = movie["budget"]
    return False


def dedup_reissue_duplicates(movies: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Collapse distinct records with the same normalized title and nearly identical gross (keeps earliest year)."""
    kept: List[Dict[str, Any]] = []
    for movie in sorted(movies, key=lambda m: (m["year"], -m["nominal"])):
        norm = normalize_title(movie["title"])
        duplicate = False
        for existing in kept:
            if normalize_title(existing["title"]) == norm:
                hi = max(existing["nominal"], movie["nominal"])
                if hi > 0 and abs(existing["nominal"] - movie["nominal"]) / hi < 0.01:
                    duplicate = True
                    break
        if not duplicate:
            kept.append(movie)
    return kept


def merge_curated_and_patches(movies: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    # Build lookup by Q-ID and normalized title + year
    by_qid: Dict[str, Dict[str, Any]] = {}
    for m in movies:
        if m.get("_qid"):
            by_qid[m["_qid"]] = m

    matched_ids = set()

    for spec in CURATED_CLASSICS:
        target: Optional[Dict[str, Any]] = None
        if spec.get("qid") and spec["qid"] in by_qid:
            target = by_qid[spec["qid"]]
        else:
            alias_set = {normalize_title(a) for a in spec.get("aliases", [spec["title"]])}
            for m in movies:
                if normalize_title(m["title"]) in alias_set and abs(m["year"] - spec["year"]) <= 1:
                    target = m
                    break

        mult = CPI_BY_YEAR[TARGET_YEAR] / CPI_BY_YEAR[spec["year"]]
        adjusted = round(compute_adjusted_usd(spec["nominal"], spec["year"], TARGET_YEAR))

        if target:
            target["title"] = spec["title"]
            target["year"] = spec["year"]
            target["id"] = slugify(spec["title"], spec["year"])
            target["genre"] = spec["genre"]
            target["nominal"] = spec["nominal"]
            target["budget"] = spec["budget"] if spec["budget"] is not None else target.get("budget")
            target["wiki2025Benchmark"] = spec["wiki2025Benchmark"]
            target["note"] = f"{spec['note']} Single-year BLS CPI-U multiplier: {mult:.2f}x."
            target["adjusted2026"] = adjusted
            matched_ids.add(id(target))
        else:
            entry = {
                "_qid": spec.get("qid"),
                "id": slugify(spec["title"], spec["year"]),
                "title": spec["title"],
                "year": spec["year"],
                "genre": spec["genre"],
                "nominal": spec["nominal"],
                "budget": spec["budget"],
                "wiki2025Benchmark": spec["wiki2025Benchmark"],
                "note": f"{spec['note']} Single-year BLS CPI-U multiplier: {mult:.2f}x.",
                "adjusted2026": adjusted,
            }
            movies.append(entry)
            matched_ids.add(id(entry))

    for m in movies:
        key = (normalize_title(m["title"]), m["year"])
        patch = BENCHMARK_PATCHES.get(key)
        if patch:
            if patch.get("budget") and not m.get("budget"):
                m["budget"] = patch["budget"]
            if patch.get("wiki2025Benchmark") is not None:
                m["wiki2025Benchmark"] = patch["wiki2025Benchmark"]
            if patch.get("note_suffix") and patch["note_suffix"] not in m["note"]:
                m["note"] = f"{m['note']}{patch['note_suffix']}"

    return movies


def fetch_hollywood_movies(limit: int = 1000, min_revenue: int = 10_000_000) -> List[Dict[str, Any]]:
    session = requests.Session()
    by_qid: Dict[str, Dict[str, Any]] = {}

    for start_y, end_y, chunk_lim, min_override in ERA_CHUNKS:
        eff_min = min_override if min_override is not None else min_revenue
        print(f"Querying Wikidata for {start_y}-{end_y} Hollywood films (min ${eff_min:,})...")
        query = build_sparql_query(start_y, end_y, eff_min, chunk_lim)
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
            if upsert_by_qid(by_qid, movie):
                added += 1

        print(f"  Loaded {added} new films from {start_y}-{end_y} (total unique: {len(by_qid)})")
        time.sleep(1.5)

    # Fetch priority classic Q-IDs directly in case any chunk timed out or missed them
    print("Fetching priority classic Wikidata records...")
    try:
        for row in run_sparql(session, build_priority_query(PRIORITY_QIDS)):
            movie = parse_binding(row)
            if movie:
                upsert_by_qid(by_qid, movie)
    except Exception as exc:
        print(f"  [warn] Priority Q-ID fetch failed (falling back to curated records): {exc}", file=sys.stderr)

    movies = dedup_reissue_duplicates(list(by_qid.values()))
    movies = merge_curated_and_patches(movies)

    # Ensure unique IDs and strip internal _qid field
    seen_ids = set()
    cleaned: List[Dict[str, Any]] = []
    for m in sorted(movies, key=lambda r: r["adjusted2026"], reverse=True):
        m.pop("_qid", None)
        if m["id"] in seen_ids:
            continue
        seen_ids.add(m["id"])
        cleaned.append(m)

    # Keep curated/benchmark rows even if limit trims the tail
    if len(cleaned) > limit:
        pinned = [m for m in cleaned if m.get("wiki2025Benchmark") is not None]
        others = [m for m in cleaned if m.get("wiki2025Benchmark") is None]
        cleaned = sorted((pinned + others[: max(0, limit - len(pinned))]), key=lambda r: r["adjusted2026"], reverse=True)

    return cleaned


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
        "source": "Wikidata (CC0 Public Domain) + Wikipedia benchmarks + U.S. BLS CPI-U",
        "target_year": TARGET_YEAR,
        "cpi_baseline": CPI_BY_YEAR[TARGET_YEAR],
        "count": len(movies),
        "movies": movies,
    }
    out_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"Done! Wrote {len(movies)} Hollywood movies to {out_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())