"""Kommandolinje: mfkn-graph {scrape,extract,load,embed,export-csv,stats,all}."""
from __future__ import annotations

import argparse
import logging
import sys

from . import config


def _neo4j_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("--uri", default=config.NEO4J_URI)
    p.add_argument("--user", default=config.NEO4J_USER)
    p.add_argument("--password", default=config.NEO4J_PASSWORD)
    p.add_argument("--database", default=config.NEO4J_DATABASE)
    p.add_argument("--keep", action="store_true", help="slet IKKE eksisterende graf før load")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="mfkn-graph", description="Grafdatabase over MFKN-afgørelser")
    ap.add_argument("-v", "--verbose", action="store_true")
    sub = ap.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("scrape", help="hent afgørelser til data/raw")
    s.add_argument("--full", action="store_true", help="hent alt (ellers kun nye)")
    s.add_argument("--limit", type=int)

    sub.add_parser("extract", help="data/raw → data/extracted")
    sub.add_parser("stats", help="dækningsrapport for data/extracted")

    ld = sub.add_parser("load", help="data/extracted → Neo4j")
    _neo4j_args(ld)

    em = sub.add_parser("embed", help="data/raw → Tekstafsnit med embeddings i Neo4j (semantisk søgning)")
    em.add_argument("--uri", default=config.NEO4J_URI)
    em.add_argument("--user", default=config.NEO4J_USER)
    em.add_argument("--password", default=config.NEO4J_PASSWORD)
    em.add_argument("--database", default=config.NEO4J_DATABASE)
    em.add_argument("--all", dest="alle", action="store_true", help="embed også afgørelser der allerede har Tekstafsnit")
    em.add_argument("--limit", type=int, help="kun de første N afgørelser (test)")

    ex = sub.add_parser("export-csv", help="data/extracted → data/csv (neo4j-admin import)")
    ex.add_argument("--out", default=str(config.CSV_DIR))

    al = sub.add_parser("all", help="scrape + extract + load + embed")
    al.add_argument("--full", action="store_true")
    _neo4j_args(al)

    a = ap.parse_args(argv)
    logging.basicConfig(level=logging.DEBUG if a.verbose else logging.INFO,
                        format="%(asctime)s %(levelname)s %(message)s", datefmt="%H:%M:%S")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("neo4j").setLevel(logging.WARNING)

    if a.cmd in ("scrape", "all"):
        from .scrape import scrape
        res = scrape(full=a.full, limit=getattr(a, "limit", None))
        print(f"Scrape: {res.get('nye')} nye, {res.get('opdaterede')} opdaterede, {res.get('unikke')} unikke i alt")
    if a.cmd in ("extract", "all"):
        from .pipeline import extract_all
        print("Extract:", extract_all())
    if a.cmd in ("load", "all"):
        from .graph.load_neo4j import load_dir
        res = load_dir(uri=a.uri, user=a.user, password=a.password, database=a.database, reset=not a.keep)
        print("Load – noder:", res.get("noder"))
        print("Load – relationer:", res.get("relationer"))
        print(f"Åbn http://localhost:7474 og log ind som {a.user}.")
    if a.cmd in ("embed", "all"):
        from .search.embed import embed_all
        res = embed_all(uri=a.uri, user=a.user, password=a.password, database=a.database,
                        only_missing=not getattr(a, "alle", False), limit=getattr(a, "limit", None))
        print("Embed:", res)
    if a.cmd == "export-csv":
        from .graph.export_csv import export_csv
        from .graph.load_neo4j import iter_extracted
        print(export_csv(iter_extracted(), a.out))
    if a.cmd == "stats":
        from .report import format_stats, stats
        print(format_stats(stats()))
    return 0


if __name__ == "__main__":
    sys.exit(main())
