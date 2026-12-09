"""Kommandolinje: mfkn-graph {scrape,extract,load,embed,analyse,praksislinjer,load-praksis,praksis-efterbehandling,principielle,gennemgang,export-csv,stats,all}."""
from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

from . import config


def _neo4j_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("--uri", default=config.NEO4J_URI)
    p.add_argument("--user", default=config.NEO4J_USER)
    p.add_argument("--password", default=config.NEO4J_PASSWORD)
    p.add_argument("--database", default=config.NEO4J_DATABASE)
    p.add_argument("--reset", action="store_true",
                   help="slet HELE databasen (inkl. Tekstafsnit og praksislag) før load")
    p.add_argument("--keep", action="store_true",
                   help="(default) bevar eksisterende graf, embeddings og praksislag")


def _llm_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("--model", default=None, help=f"default {config.PRAKSIS_MODEL} (MFKN_PRAKSIS_MODEL)")
    p.add_argument("--direkte", action="store_true", help="direkte kald i stedet for Message Batches (små kørsler)")
    p.add_argument("--yes", action="store_true", help="start kørslen (uden: kun omkostningsestimat)")
    p.add_argument("--resume", metavar="BATCH", help="genoptag en oprettet batch (id fra data/llm/batches.json)")
    p.add_argument("--lokalt-estimat", action="store_true", help="estimér lokalt (tegn/3,3) uden API-kald")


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

    an = sub.add_parser("analyse", help="trin 1: LLM-analyse af afgørelser (retsspørgsmål, praksisudsagn). Uden --yes: kun estimat")
    g = an.add_mutually_exclusive_group()
    g.add_argument("--pilot", type=int, metavar="N", help="stratificeret pilotudtræk på N afgørelser")
    g.add_argument("--ids", nargs="+", metavar="ID", help="afgørelses-id'er eller journalnumre")
    g.add_argument("--alle", action="store_true", help="alle afgørelser (springer gyldige analyser over)")
    _llm_args(an)
    an.add_argument("--force", action="store_true", help="kør også afgørelser der allerede har gyldig analyse")
    an.add_argument("--max-tokens", type=int)

    pl = sub.add_parser("praksislinjer", help="trin 2: syntese af praksislinjer fra de gemte analyser. Uden --yes: kun estimat")
    _llm_args(pl)
    pl.add_argument("--min-udsagn", type=int, default=3)
    pl.add_argument("--force", action="store_true")

    lp = sub.add_parser("load-praksis", help="data/llm → Neo4j (Retsspoergsmaal, Praksislinje); ingen API-kald")
    lp.add_argument("--uri", default=config.NEO4J_URI)
    lp.add_argument("--user", default=config.NEO4J_USER)
    lp.add_argument("--password", default=config.NEO4J_PASSWORD)
    lp.add_argument("--database", default=config.NEO4J_DATABASE)

    sub.add_parser("praksis-efterbehandling", help="aktualitetsadvarsler og overlappende praksislinjer (graf → graf); "
                                                   "ingen API-kald (køres også af load-praksis)")
    vw = sub.add_parser("viewer", help="eksportér grafen til en statisk viewer (virker uden Neo4j) og vis den i browseren")
    vw.add_argument("--ud", type=Path, default=None, help="mappe til siden (default data/viewer)")
    vw.add_argument("--port", type=int, default=8765)
    vw.add_argument("--ingen-eksport", action="store_true", help="vis en eksisterende eksport (kræver ikke Neo4j)")
    vw.add_argument("--kun-eksport", action="store_true", help="eksportér uden at starte serveren")
    vw.add_argument("--zip", action="store_true", help="pak siden som zip til deling (kolleger åbner index.html)")
    vw.add_argument("--ikke-aabn", action="store_true", help="åbn ikke browseren")
    sub.add_parser("principielle", help="principielle afgørelser ud fra henvisninger mellem sager (graf → graf); ingen API-kald")

    gg = sub.add_parser("gennemgang", help="HTML-gennemgangsark af analyserne (data/llm/gennemgang.html)")
    gg.add_argument("--ids", nargs="+", metavar="ID", help="kun disse afgørelser (default: alle gyldige analyser)")
    gg.add_argument("--ud", help="uddatafil")

    kt = sub.add_parser("klagertyper",
                        help="udfyld `klagertyper` på analyser med `ukendt`: gratis regex (pas A) + evt. Haiku (pas B)")
    kt.add_argument("--ids", nargs="+", metavar="ID", help="kun disse afgørelses-id'er")
    kt.add_argument("--med-llm", action="store_true", help="kør også Haiku-klassifikation på resterende `ukendt`-sager (pas B)")
    kt.add_argument("--dry-run", action="store_true", help="vis resultat uden at ændre JSON-filer")
    _llm_args(kt)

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
        res = load_dir(uri=a.uri, user=a.user, password=a.password, database=a.database, reset=a.reset and not a.keep)
        print("Load – noder:", res.get("noder"))
        print("Load – relationer:", res.get("relationer"))
        print(f"Åbn http://localhost:7474 og log ind som {a.user}.")
    if a.cmd in ("embed", "all"):
        from .search.embed import embed_all
        res = embed_all(uri=a.uri, user=a.user, password=a.password, database=a.database,
                        only_missing=not getattr(a, "alle", False), limit=getattr(a, "limit", None))
        print("Embed:", res)
    if a.cmd == "analyse":
        from .praksis.run import analyse
        if not (a.resume or a.pilot or a.ids or a.alle):
            ap.error("analyse: angiv --pilot N, --ids …, --alle eller --resume BATCH")
        analyse(ids=a.ids, pilot=a.pilot, alle=a.alle, model=a.model, mode="direkte" if a.direkte else "batch",
                yes=a.yes, resume=a.resume, force=a.force, lokalt=True if a.lokalt_estimat else None,
                max_tokens=a.max_tokens)
    if a.cmd == "praksislinjer":
        from .praksis.run import praksislinjer
        praksislinjer(min_udsagn=a.min_udsagn, model=a.model, mode="direkte" if a.direkte else "batch", yes=a.yes,
                      resume=a.resume, force=a.force, lokalt=True if a.lokalt_estimat else None)
    if a.cmd == "viewer":
        from .viewer import eksport, server
        mappe = a.ud or server.STANDARD_MAPPE
        if not a.ingen_eksport:
            print("Eksport:", eksport.eksporter(mappe))
        elif not (mappe / "index.html").exists():
            print(f"Ingen eksport i {mappe}; kør uden --ingen-eksport (kræver Neo4j).")
            return 1
        if a.zip:
            print("Zip:", server.zip_mappe(mappe))
        if not a.kun_eksport:
            server.serve(mappe, a.port, aabn=not a.ikke_aabn)
        return 0
    if a.cmd == "principielle":
        from .praksis.principiel import koer
        koer()
        return 0
    if a.cmd == "load-praksis":
        from .praksis.load import load_praksis
        print("Load-praksis:", load_praksis(uri=a.uri, user=a.user, password=a.password, database=a.database))
    if a.cmd == "praksis-efterbehandling":
        from .praksis import efterbehandling
        print("Efterbehandling:", efterbehandling.koer_db())
    if a.cmd == "gennemgang":
        from .praksis.review import gennemgang
        print("Skrev", gennemgang(ids=a.ids, ud=a.ud))
    if a.cmd == "klagertyper":
        from .praksis.klagertype import udfyld_klagertyper
        udfyld_klagertyper(ids=a.ids, med_llm=a.med_llm, model=a.model, mode="direkte" if a.direkte else "batch",
                           yes=a.yes, resume=a.resume, lokalt=True if a.lokalt_estimat else None, dry_run=a.dry_run)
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
