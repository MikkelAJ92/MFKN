"""Skriv praksistolkning til Neo4j (design §3). Kører fra de gemte JSON-filer — ingen API-kald.

Idempotent: noder MERGE'es på id, relationer MERGE'es. Genindlæsning af en afgørelse erstatter dens gamle
`Retsspoergsmaal`-noder; genindlæsning af en gruppe erstatter dens `Praksislinje`-noder. Rører aldrig andre noder
end `Retsspoergsmaal`/`Praksislinje` (og SÆTTER analyse_*-properties på eksisterende `Afgoerelse`-noder).
"""
from __future__ import annotations

import json
import logging
import time
from typing import Any, Callable

from .. import config
from . import lovhistorik

log = logging.getLogger(__name__)

RS_VECTOR = "retsspoergsmaal_embedding"
PL_VECTOR = "praksislinje_embedding"
RS_FULLTEXT = "retsspoergsmaal_tekst"
PL_FULLTEXT = "praksislinje_tekst"


def ensure_indexes(session, dim: int) -> None:
    for stmt in (
        "CREATE CONSTRAINT retsspoergsmaal_id IF NOT EXISTS FOR (r:Retsspoergsmaal) REQUIRE r.id IS UNIQUE",
        "CREATE CONSTRAINT praksislinje_id IF NOT EXISTS FOR (p:Praksislinje) REQUIRE p.id IS UNIQUE",
        "CREATE INDEX retsspoergsmaal_dato IF NOT EXISTS FOR (r:Retsspoergsmaal) ON (r.dato)",
        "CREATE INDEX retsspoergsmaal_type IF NOT EXISTS FOR (r:Retsspoergsmaal) ON (r.type)",
        "CREATE INDEX praksislinje_gruppe IF NOT EXISTS FOR (p:Praksislinje) ON (p.gruppe_id)",
    ):
        session.run(stmt).consume()
    for navn, label in ((RS_VECTOR, "Retsspoergsmaal"), (PL_VECTOR, "Praksislinje")):
        session.run(
            f"CREATE VECTOR INDEX {navn} IF NOT EXISTS FOR (n:{label}) ON (n.embedding) "
            "OPTIONS {indexConfig: {`vector.dimensions`: $dim, `vector.similarity_function`: 'cosine'}}",
            dim=dim).consume()
    session.run(f"CREATE FULLTEXT INDEX {RS_FULLTEXT} IF NOT EXISTS FOR (n:Retsspoergsmaal) "
                "ON EACH [n.spoergsmaal, n.praksisudsagn] OPTIONS {indexConfig: {`fulltext.analyzer`: 'danish'}}").consume()
    session.run(f"CREATE FULLTEXT INDEX {PL_FULLTEXT} IF NOT EXISTS FOR (n:Praksislinje) "
                "ON EACH [n.titel, n.gaeldende_praksis] OPTIONS {indexConfig: {`fulltext.analyzer`: 'danish'}}").consume()


_SLET_RS = "MATCH (r:Retsspoergsmaal)-[:I_AFGOERELSE]->(a:Afgoerelse {id: $id}) DETACH DELETE r"
_AFG = """
MATCH (a:Afgoerelse {id: $id})
SET a.analyse_resume = $resume, a.analyse_udfald = $udfald, a.projekttype = $projekttype, a.klagertyper = $klagertyper,
    a.praksisaendring = $aendres, a.praksisaendring_begrundelse = $begrundelse,
    a.analyse_model = $model, a.analyse_version = $version
RETURN a.id AS id"""
_RS = """
UNWIND $rows AS row
MATCH (a:Afgoerelse {id: row.afg})
MERGE (r:Retsspoergsmaal {id: row.id})
SET r.spoergsmaal = row.spoergsmaal, r.svar = row.svar, r.type = row.type, r.praksisudsagn = row.praksisudsagn,
    r.afgoerende_fakta = row.afgoerende_fakta, r.citat = row.citat, r.citat_verificeret = row.citat_verificeret,
    r.vaegt = row.vaegt, r.bestemmelser_tekst = row.bestemmelser_tekst, r.henviser_til_tekst = row.henviser_til_tekst,
    r.model = row.model, r.prompt_version = row.version,
    r.dato = CASE WHEN row.dato IS NULL THEN null ELSE date(row.dato) END
WITH r, a, row
CALL db.create.setNodeVectorProperty(r, 'embedding', row.embedding)
MERGE (r)-[:I_AFGOERELSE]->(a)
RETURN count(r) AS n"""
_VEDR_BEST = """
UNWIND $rows AS row
MATCH (r:Retsspoergsmaal {id: row.id}), (b:Bestemmelse {key: row.key})
MERGE (r)-[:VEDROERER]->(b) RETURN count(*) AS n"""
_HENV_AFG = """
UNWIND $rows AS row
MATCH (r:Retsspoergsmaal {id: row.id}), (b:Afgoerelse {id: row.mal})
MERGE (r)-[:HENVISER_TIL]->(b) RETURN count(*) AS n"""
_HENV_DOM = """
UNWIND $rows AS row
MATCH (r:Retsspoergsmaal {id: row.id}), (d:Dom {key: row.key})
MERGE (r)-[:HENVISER_TIL]->(d) RETURN count(*) AS n"""

_SLET_PL = "MATCH (p:Praksislinje {gruppe_id: $gid}) DETACH DELETE p"
_PL = """
UNWIND $rows AS row
MERGE (p:Praksislinje {id: row.id})
SET p.titel = row.titel, p.gaeldende_praksis = row.gaeldende_praksis, p.udvikling = row.udvikling,
    p.styrke = row.styrke, p.antal_afgoerelser = row.antal_afgoerelser,
    p.periode_fra = CASE WHEN row.fra IS NULL THEN null ELSE date(row.fra) END,
    p.periode_til = CASE WHEN row.til IS NULL THEN null ELSE date(row.til) END,
    p.senest_bekraeftet = CASE WHEN row.senest_bekraeftet IS NULL THEN null ELSE date(row.senest_bekraeftet) END,
    p.aktualitet = row.aktualitet, p.aktualitet_begrundelse = row.aktualitet_begrundelse,
    p.lovskift_efter = row.lovskift_efter, p.lovfamilie = row.lovfamilie,
    p.qa = row.qa,
    p.model = row.model, p.prompt_version = row.version, p.gruppe_id = row.gruppe_id, p.gruppe_navn = row.gruppe_navn,
    p.opdateret = datetime()
WITH p, row
CALL db.create.setNodeVectorProperty(p, 'embedding', row.embedding)
RETURN count(p) AS n"""
_PL_BASERET = """
UNWIND $rows AS row
MATCH (p:Praksislinje {id: row.id}), (r:Retsspoergsmaal {id: row.rs})
MERGE (p)-[x:BASERET_PAA]->(r) SET x.rolle = row.rolle RETURN count(*) AS n"""
_PL_VEDR_B = """
UNWIND $rows AS row
MATCH (p:Praksislinje {id: row.id}), (b:Bestemmelse {key: row.key}) MERGE (p)-[:VEDROERER]->(b) RETURN count(*) AS n"""
_PL_VEDR_FAM = """
UNWIND $rows AS row
MATCH (p:Praksislinje {id: row.id})-[:BASERET_PAA]->(:Retsspoergsmaal)-[:VEDROERER]->(b:Bestemmelse)
WITH DISTINCT p, b MERGE (p)-[:VEDROERER]->(b) RETURN count(*) AS n"""
_PL_VEDR_E = """
UNWIND $rows AS row
MATCH (p:Praksislinje {id: row.id}), (e:Emne {navn: row.navn}) MERGE (p)-[:VEDROERER]->(e) RETURN count(*) AS n"""


def _rs_tekst(rs: dict[str, Any]) -> str:
    return f"{rs['spoergsmaal']}\n{rs['praksisudsagn']}"


def _pl_tekst(l: dict[str, Any]) -> str:
    return f"{l['titel']}\n{l['gaeldende_praksis']}"


def _dato_str(d: Any) -> str | None:
    return str(d)[:10] if d else None


def load_praksis(uri: str | None = None, user: str | None = None, password: str | None = None,
                 database: str | None = None, analyser: dict[str, dict[str, Any]] | None = None,
                 linjer: list[dict[str, Any]] | None = None, embed_fn: Callable[[list[str]], list[list[float]]] | None = None,
                 batch_size: int = 200) -> dict[str, Any]:
    """Indlæs gemte analyser og praksislinjer. -> tællere."""
    from neo4j import GraphDatabase

    from . import run

    t0 = time.time()
    analyser = run.laes_analyser() if analyser is None else analyser
    alle_linjer = linjer is None  # fra data/llm: grafens praksislinjer fra grupper uden fil er forældede
    linjer = run.laes_praksislinjer() if linjer is None else linjer
    if alle_linjer:  # manuelle rettelser fra kvalitetskontrollen (data/llm/qa/rettelser.json)
        from . import rettelser
        log.info("rettelser: %s", rettelser.anvend(linjer))
    if embed_fn is None:
        from ..search.embed import embed_passages as embed_fn

    # 1. embeddings (før vi rører grafen)
    rs_rader: list[dict[str, Any]] = []
    for afg_id, r in sorted(analyser.items()):
        for n, (rs, v) in enumerate(zip(r["analyse"]["retsspoergsmaal"], r["verifikation"]), 1):
            dato = (r.get("afgoerelse") or {}).get("dato")
            keys = [b["key"] for b in lovhistorik.tidsret_bestemmelser(v["bestemmelser"], dato) if b.get("key")]
            rs_rader.append({
                "afg": afg_id, "id": f"{afg_id}#rs{n}", "spoergsmaal": rs["spoergsmaal"], "svar": rs["svar"],
                "type": rs["type"], "praksisudsagn": rs["praksisudsagn"], "afgoerende_fakta": rs["afgoerende_fakta"],
                "citat": rs["citat"], "citat_verificeret": bool(v["citat_verificeret"]), "vaegt": rs["vaegt"],
                "bestemmelser_tekst": rs["bestemmelser"], "henviser_til_tekst": rs["henviser_til"],
                "model": r["model"], "version": r["prompt_version"], "dato": _dato_str((r.get("afgoerelse") or {}).get("dato")),
                "keys": list(dict.fromkeys(keys)), "jnr": v["henvisninger"]["jnr"], "domme": v["henvisninger"]["domme"]})
    pl_rader = []
    rs_dato = {x["id"]: x["dato"] for x in rs_rader}
    for g in linjer:
        for l in g["linjer"]:
            ids = [*l["ledende"], *l["stoettende"], *l["afvigende"]]
            datoer = sorted(d for d in (rs_dato.get(i) for i in ids) if d)
            pl_rader.append({
                "id": l["id"], "titel": l["titel"], "gaeldende_praksis": l["gaeldende_praksis"], "udvikling": l["udvikling"],
                "styrke": l["styrke"], "antal_afgoerelser": len({i.split("#")[0] for i in ids}),
                "fra": l.get("periode_fra") or (datoer[0] if datoer else None),
                "til": l.get("periode_til") or (datoer[-1] if datoer else None),
                "senest_bekraeftet": l.get("senest_bekraeftet"), "aktualitet": l.get("aktualitet"),
                "aktualitet_begrundelse": l.get("aktualitet_begrundelse"), "lovskift_efter": l.get("lovskift_efter") or [],
                "qa": json.dumps(l["qa"], ensure_ascii=False) if l.get("qa") else None,
                "lovfamilie": g["gruppe"]["key"] if g["gruppe"]["type"] == "familie" else None, "model": g["model"],
                "version": g["prompt_version"], "gruppe_id": g["id"], "gruppe_navn": g["gruppe"]["navn"],
                "gruppe": g["gruppe"], "roller": [(i, rolle) for rolle in ("ledende", "stoettende", "afvigende")
                                                   for i in l[rolle]]})
    vecs = embed_fn([_rs_tekst(x) for x in rs_rader] + [_pl_tekst(l) for g in linjer for l in g["linjer"]]) \
        if (rs_rader or pl_rader) else []
    dim = len(vecs[0]) if vecs else 0
    for x, v in zip(rs_rader, vecs[:len(rs_rader)]):
        x["embedding"] = list(map(float, v))
    for x, v in zip(pl_rader, vecs[len(rs_rader):]):
        x["embedding"] = list(map(float, v))

    stats = {"afgoerelser": 0, "afgoerelser_ikke_i_graf": 0, "retsspoergsmaal": 0, "vedroerer_bestemmelse": 0,
             "henviser_til": 0, "praksislinjer": 0, "baseret_paa": 0, "praksislinjer_vedroerer": 0}
    drv = GraphDatabase.driver(uri or config.NEO4J_URI, auth=(user or config.NEO4J_USER, password or config.NEO4J_PASSWORD))
    with drv, drv.session(database=database or config.NEO4J_DATABASE) as s:
        if dim:
            ensure_indexes(s, dim)
        jnr_map = {r["j"]: r["id"] for r in s.run("MATCH (a:Afgoerelse) UNWIND a.jnr AS j RETURN j, a.id AS id")}
        by_afg: dict[str, list[dict[str, Any]]] = {}
        for x in rs_rader:
            by_afg.setdefault(x["afg"], []).append(x)
        for afg_id, r in sorted(analyser.items()):
            a = r["analyse"]
            rows = by_afg.get(afg_id, [])

            def tx(t, r=r, a=a, rows=rows, afg_id=afg_id):
                t.run(_SLET_RS, id=afg_id).consume()
                ok = t.run(_AFG, id=afg_id, resume=a["resume"], udfald=a.get("udfald"), projekttype=a["projekttype"], klagertyper=a["klagertyper"],
                           aendres=a["praksisaendring"]["aendres"], begrundelse=a["praksisaendring"]["begrundelse"],
                           model=r["model"], version=r["prompt_version"]).single()
                if ok is None:
                    return None
                n = {"rs": 0, "best": 0, "henv": 0}
                for i in range(0, len(rows), batch_size):
                    part = rows[i:i + batch_size]
                    n["rs"] += t.run(_RS, rows=part).single()["n"]
                    n["best"] += t.run(_VEDR_BEST, rows=[{"id": x["id"], "key": k} for x in part for k in x["keys"]]).single()["n"]
                    n["henv"] += t.run(_HENV_AFG, rows=[{"id": x["id"], "mal": jnr_map[j]} for x in part for j in x["jnr"]
                                                                if j in jnr_map and jnr_map[j] != afg_id]).single()["n"]
                    n["henv"] += t.run(_HENV_DOM, rows=[{"id": x["id"], "key": k} for x in part for k in x["domme"]]).single()["n"]
                return n

            res = s.execute_write(tx)
            if res is None:
                stats["afgoerelser_ikke_i_graf"] += 1
                log.warning("afgørelse %s findes ikke i grafen; analysen springes over", afg_id)
                continue
            stats["afgoerelser"] += 1
            stats["retsspoergsmaal"] += res["rs"]
            stats["vedroerer_bestemmelse"] += res["best"]
            stats["henviser_til"] += res["henv"]

        for g in linjer:
            mine = [x for x in pl_rader if x["gruppe_id"] == g["id"]]

            def txp(t, g=g, mine=mine):
                t.run(_SLET_PL, gid=g["id"]).consume()
                if not mine:
                    return {"pl": 0, "bp": 0, "v": 0}
                n = {"pl": t.run(_PL, rows=mine).single()["n"], "bp": 0, "v": 0}
                n["bp"] = t.run(_PL_BASERET, rows=[{"id": x["id"], "rs": i, "rolle": rolle} for x in mine
                                                   for i, rolle in x["roller"]]).single()["n"]
                gr = g["gruppe"]
                if gr["type"] == "bestemmelse":
                    n["v"] = t.run(_PL_VEDR_B, rows=[{"id": x["id"], "key": gr["key"]} for x in mine]).single()["n"]
                elif gr["type"] == "familie":  # alle bestemmelser (på tværs af lovudgaver), som linjens udsagn angår
                    n["v"] = t.run(_PL_VEDR_FAM, rows=[{"id": x["id"]} for x in mine]).single()["n"]
                else:
                    n["v"] = t.run(_PL_VEDR_E, rows=[{"id": x["id"], "navn": gr["key"]} for x in mine]).single()["n"]
                return n

            res = s.execute_write(txp)
            stats["praksislinjer"] += res["pl"]
            stats["baseret_paa"] += res["bp"]
            stats["praksislinjer_vedroerer"] += res["v"]
        if alle_linjer:
            stats["praksislinjer_foraeldede_slettet"] = s.run(
                "MATCH (p:Praksislinje) WHERE NOT p.gruppe_id IN $gids DETACH DELETE p RETURN count(*) AS n",
                gids=[g["id"] for g in linjer]).single()["n"]
        if dim:
            s.run("CALL db.awaitIndexes(300)").consume()
            s.run("MERGE (m:Meta {key:'praksis'}) SET m.embedding_model = $m, m.dim = $d, m.prompt_version = $v, "
                  "m.opdateret = datetime()", m=config.EMBEDDING_MODEL, d=dim, v=next(iter(analyser.values()))["prompt_version"]
                  if analyser else None).consume()
        if linjer:
            from . import efterbehandling
            stats["efterbehandling"] = efterbehandling.koer(s)
    stats["sekunder"] = round(time.time() - t0, 1)
    return stats
