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
        "CREATE CONSTRAINT klagertype_navn IF NOT EXISTS FOR (k:KlagerType) REQUIRE k.navn IS UNIQUE",
        "CREATE CONSTRAINT meta_key IF NOT EXISTS FOR (m:Meta) REQUIRE m.key IS UNIQUE",
        "CREATE INDEX retsspoergsmaal_dato IF NOT EXISTS FOR (r:Retsspoergsmaal) ON (r.dato)",
        "CREATE INDEX retsspoergsmaal_type IF NOT EXISTS FOR (r:Retsspoergsmaal) ON (r.type)",
        "CREATE INDEX retsspoergsmaal_vaegt IF NOT EXISTS FOR (r:Retsspoergsmaal) ON (r.vaegt)",
        "CREATE INDEX retsspoergsmaal_verif IF NOT EXISTS FOR (r:Retsspoergsmaal) ON (r.citat_verificeret)",
        "CREATE INDEX praksislinje_gruppe IF NOT EXISTS FOR (p:Praksislinje) ON (p.gruppe_id)",
        "CREATE INDEX praksislinje_styrke IF NOT EXISTS FOR (p:Praksislinje) ON (p.styrke)",
        "CREATE INDEX praksislinje_akt IF NOT EXISTS FOR (p:Praksislinje) ON (p.aktualitet)",
        "CREATE INDEX praksislinje_kontrol IF NOT EXISTS FOR (p:Praksislinje) ON (p.kontrol_status)",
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
_SLET_KLAGET = "MATCH (a:Afgoerelse {id: $id})-[r:KLAGET_AF]->(:KlagerType) DELETE r"
_KLAGET = """
UNWIND $typer AS kt
MATCH (a:Afgoerelse {id: $id})
MERGE (k:KlagerType {navn: kt})
MERGE (a)-[:KLAGET_AF {metode: $metode}]->(k)
RETURN count(k) AS n"""
_AFG = """
MATCH (a:Afgoerelse {id: $id})
SET a.analyse_resume = $resume, a.analyse_udfald = $analyse_udfald, a.projekttype = $projekttype,
    a.klagertyper = $klagertyper, a.praksisaendring = $aendres, a.praksisaendring_begrundelse = $begrundelse,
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
MATCH (r:Retsspoergsmaal {id: row.id})
MERGE (ra:Retsakt {key: row.rk})
  ON CREATE SET ra.navn = row.rnavn, ra.type = row.rtyp, ra.forkortelse = row.rfork
MERGE (b:Bestemmelse {key: row.key})
  ON CREATE SET b.retsakt_key = row.rk, b.paragraf = row.p, b.label = row.key
MERGE (b)-[:DEL_AF]->(ra)
MERGE (r)-[x:VEDROERER]->(b)
SET x.metode = row.metode
RETURN count(x) AS n"""
_VEDR_BEST_EKS = """
UNWIND $rows AS row
MATCH (r:Retsspoergsmaal {id: row.id}), (b:Bestemmelse {key: row.key})
MERGE (r)-[x:VEDROERER]->(b)
SET x.metode = row.metode
RETURN count(x) AS n"""
_CIT_AFG = """
UNWIND $rows AS row
MATCH (r:Retsspoergsmaal {id: row.id}), (b:Afgoerelse {id: row.mal})
MERGE (r)-[x:CITERER_AFGOERELSE]->(b)
SET x.metode = row.metode
RETURN count(x) AS n"""
_CIT_REF = """
UNWIND $rows AS row
MATCH (r:Retsspoergsmaal {id: row.id}), (ref:ReferenceAfgoerelse {key: row.key})
MERGE (r)-[x:CITERER_AFGOERELSE]->(ref)
SET x.metode = row.metode
RETURN count(x) AS n"""
_CIT_DOM = """
UNWIND $rows AS row
MATCH (r:Retsspoergsmaal {id: row.id}), (d:Dom {key: row.key})
MERGE (r)-[x:CITERER_DOM]->(d)
SET x.metode = row.metode
RETURN count(x) AS n"""
_DOK_I = """
UNWIND $rows AS row
MATCH (r:Retsspoergsmaal {id: row.id}), (t:Tekstafsnit {id: row.tid})
MERGE (r)-[:DOKUMENTERET_I]->(t)
RETURN count(*) AS n"""

_SLET_PL = "MATCH (p:Praksislinje {gruppe_id: $gid}) DETACH DELETE p"
_PL = """
UNWIND $rows AS row
MERGE (p:Praksislinje {id: row.id})
SET p.titel = row.titel, p.gaeldende_praksis = row.gaeldende_praksis, p.udvikling = row.udvikling,
    p.styrke = row.styrke, p.antal_afgoerelser = row.antal_afgoerelser,
    p.periode_fra = CASE WHEN row.fra IS NULL THEN null ELSE date(row.fra) END,
    p.periode_til = CASE WHEN row.til IS NULL THEN null ELSE date(row.til) END,
    p.aktualitet = row.aktualitet, p.aktualitet_begrundelse = row.aktualitet_begrundelse,
    p.senest_bekraeftet = CASE WHEN row.senest_bekraeftet IS NULL THEN null ELSE date(row.senest_bekraeftet) END,
    p.lovskift_efter = row.lovskift_efter, p.lovfamilie = row.lovfamilie,
    p.qa = row.qa,
    p.kontrol_status = row.kontrol_status,
    p.kontrol_dato = CASE WHEN row.kontrol_dato IS NULL THEN null ELSE date(row.kontrol_dato) END,
    p.kontrol_kilde = row.kontrol_kilde, p.kontrol_begrundelse = row.kontrol_begrundelse,
    p.model = row.model, p.prompt_version = row.version, p.gruppe_id = row.gruppe_id, p.gruppe_navn = row.gruppe_navn,
    p.input_hash = row.input_hash, p.opdateret = datetime()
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


def _split_bestemmelse_key(key: str) -> tuple[str, str]:
    """'miljøbeskyttelsesloven § 33' -> ('miljøbeskyttelsesloven', '33');
    'habitatdirektivet art. 6' -> (..., 'art. 6'); 'miljøvurderingsloven bilag 6' -> (..., 'bilag 6')."""
    if " § " in key:
        rk, p = key.split(" § ", 1)
        return rk, p
    for sep, pref in ((" art. ", "art. "), (" bilag ", "bilag "), (" kap. ", "kap. ")):
        if sep in key:
            rk, p = key.split(sep, 1)
            return rk, pref + p
    parts = key.rsplit(" ", 1)
    return (parts[0], parts[1]) if len(parts) == 2 else (key, "")


def _match_tekstafsnit(citat: str, chunks: list[tuple[str, str]]) -> list[str]:
    """Find Tekstafsnit-id'er (normaliseret) der indeholder det verificerede citat (eller første lange del før '…')."""
    from .verify import _ELLIPSIS, normaliser

    if not citat or not chunks:
        return []
    dele = [normaliser(p).strip(" .,;:") for p in _ELLIPSIS.split(citat)]
    dele = [p for p in dele if len(p) >= 8]
    if not dele:
        nc = normaliser(citat)
        if not nc:
            return []
        dele = [nc]
    hits = [tid for tid, ntxt in chunks if all(d in ntxt for d in dele)]
    if hits:
        return hits[:2]
    # Citat kan spænde over to nabo-chunks: match første væsentlige del
    first = max(dele, key=len)
    return [tid for tid, ntxt in chunks if first in ntxt][:2]


def load_praksis(uri: str | None = None, user: str | None = None, password: str | None = None,
                 database: str | None = None, analyser: dict[str, dict[str, Any]] | None = None,
                 linjer: list[dict[str, Any]] | None = None, embed_fn: Callable[[list[str]], list[list[float]]] | None = None,
                 batch_size: int = 200, ryd_foraeldede: bool | str | None = None,
                 rettelser: dict[str, dict[str, Any]] | None = None) -> dict[str, Any]:
    """Indlæs gemte analyser og praksislinjer. -> tællere.

    `ryd_foraeldede`: slet `Praksislinje`-noder hvis `gruppe_id` ikke længere findes i de indlæste grupper; en streng
    begrænser oprydningen til grupper, hvis id starter med den (fx 'test-' i tests mod en rigtig graf)
    (default: True ved fuld indlæsning fra disk, False ved eksplicit del-liste).
    `rettelser`: manuelle QA-rettelser (default: læses fra `data/llm/qa/rettelser.json` hvis filen findes)."""
    from collections import Counter
    from neo4j import GraphDatabase

    from ..extract import law_vocab
    from . import rettelser as ret_mod, run, verify

    t0 = time.time()
    fra_disk = linjer is None
    if ryd_foraeldede is None:
        ryd_foraeldede = fra_disk
    analyser = run.laes_analyser() if analyser is None else analyser
    alle_linjer = linjer is None  # fra data/llm: grafens praksislinjer fra grupper uden fil er forældede
    linjer = run.laes_praksislinjer() if linjer is None else linjer
    # manuelle rettelser fra kvalitetskontrollen (data/llm/qa/rettelser.json): valideres og lægges på som `qa`,
    # og som kontrol_*-felter (status: ukontrolleret/bekraeftet/kontrolleret/rettet/foraeldet_kontrol)
    if rettelser is not None or alle_linjer:
        log.info("rettelser: %s", ret_mod.anvend(linjer, list(rettelser.values()) if isinstance(rettelser, dict)
                                                 else rettelser))
    if embed_fn is None:
        from ..search.embed import embed_passages as embed_fn

    # 1. embeddings (før vi rører grafen)
    rs_rader: list[dict[str, Any]] = []
    rs_best_map: dict[str, list[str]] = {}
    for afg_id, r in sorted(analyser.items()):
        metode = f"llm/{r['model']}"
        for n, (rs, v) in enumerate(zip(r["analyse"]["retsspoergsmaal"], r["verifikation"]), 1):
            dato = (r.get("afgoerelse") or {}).get("dato")
            best_items: list[dict[str, Any]] = []
            seen_k: set[str] = set()
            # Brug lagrede bestemmelser + gennormalisér evt. tidligere u-normaliserede (fx bilag/kapitel); ret derefter
            # til den dagældende lov (lovhistorik): omdøbte love kobles kun, hvis bestemmelsen allerede findes i grafen
            kandidater = list(v.get("bestemmelser") or [])
            raa_manglende = [b["raw"] for b in kandidater if not b.get("key") and b.get("raw")]
            if raa_manglende:
                kandidater.extend(verify.normaliser_bestemmelser(raa_manglende))
            for b in lovhistorik.tidsret_bestemmelser(kandidater, dato):
                k = b.get("key")
                if not k or k in seen_k or k.startswith(lovhistorik.DAGAELDENDE_PREFIX):
                    continue
                seen_k.add(k)
                rk = None if b.get("dagaeldende") else b.get("retsakt_key")
                p = None if b.get("dagaeldende") else b.get("paragraf")
                if not rk or not p:
                    rk, p = _split_bestemmelse_key(k)
                best_items.append({
                    "key": k, "rk": rk, "p": p, "kun_eksisterende": bool(b.get("dagaeldende")),
                    "rnavn": law_vocab.pretty_navn(rk), "rtyp": law_vocab.type_for_key(rk),
                    "rfork": law_vocab.forkortelse_for_key(rk), "metode": metode,
                })
            # Gennormalisér domshenvisninger (fanger også nye UfR-/4-cifrede EU-domme i eksisterende filer)
            henv_lagret = v.get("henvisninger") or {}
            henv_ny = verify.parse_henvisninger(rs.get("henviser_til") or []) if rs.get("henviser_til") else {"jnr": [], "domme": []}
            jnrs = list(dict.fromkeys([*(henv_lagret.get("jnr") or []), *henv_ny["jnr"]]))
            domme = list(dict.fromkeys([*(henv_lagret.get("domme") or []), *henv_ny["domme"]]))

            rid = f"{afg_id}#rs{n}"
            rs_best_map[rid] = [x["key"] for x in best_items]
            rs_rader.append({
                "afg": afg_id, "id": rid, "spoergsmaal": rs["spoergsmaal"], "svar": rs["svar"],
                "type": rs["type"], "praksisudsagn": rs["praksisudsagn"], "afgoerende_fakta": rs["afgoerende_fakta"],
                "citat": rs["citat"], "citat_verificeret": bool(v["citat_verificeret"]), "vaegt": rs["vaegt"],
                "bestemmelser_tekst": rs["bestemmelser"], "henviser_til_tekst": rs["henviser_til"],
                "model": r["model"], "metode": metode, "version": r["prompt_version"],
                "dato": _dato_str((r.get("afgoerelse") or {}).get("dato")),
                "best_items": best_items, "jnr": jnrs, "domme": domme})
    pl_rader = []
    rettelser_anvendt = 0
    rs_dato = {x["id"]: x["dato"] for x in rs_rader}
    for g in linjer:
        for l in g["linjer"]:
            ret_mod.kontrolfelter(l)
            if l.get("kontrol_status") == "rettet":
                rettelser_anvendt += 1
            ids = [*l["ledende"], *l["stoettende"], *l["afvigende"]]
            datoer = sorted(d for d in (rs_dato.get(i) for i in ids) if d)
            fra = _dato_str(l.get("periode_fra")) or (datoer[0] if datoer else None)
            til = _dato_str(l.get("periode_til")) or (datoer[-1] if datoer else None)
            senest = _dato_str(l.get("senest_bekraeftet")) or til
            # Udled tværgående bestemmelser som optræder på flere retsspørgsmål i linjen
            b_counts = Counter(k for i in ids for k in rs_best_map.get(i, ()))
            min_hits = max(2, int(len(ids) * 0.3 + 0.99)) if len(ids) >= 2 else 2
            ekstra_best = [k for k, c in b_counts.items() if c >= min_hits]
            pl_rader.append({
                "id": l["id"], "titel": l["titel"], "gaeldende_praksis": l["gaeldende_praksis"], "udvikling": l["udvikling"],
                "styrke": l["styrke"], "antal_afgoerelser": len({i.split("#")[0] for i in ids}),
                "fra": fra, "til": til,
                "aktualitet": l.get("aktualitet"), "aktualitet_begrundelse": l.get("aktualitet_begrundelse"),
                "senest_bekraeftet": senest, "lovskift_efter": list(l.get("lovskift_efter") or []),
                "qa": json.dumps(l["qa"], ensure_ascii=False) if l.get("qa") else None,
                "lovfamilie": g["gruppe"]["key"] if g["gruppe"]["type"] == "familie" else None,
                "kontrol_status": l.get("kontrol_status"), "kontrol_dato": _dato_str(l.get("kontrol_dato")),
                "kontrol_kilde": l.get("kontrol_kilde"), "kontrol_begrundelse": l.get("kontrol_begrundelse"),
                "model": g["model"], "version": g["prompt_version"], "gruppe_id": g["id"], "gruppe_navn": g["gruppe"]["navn"],
                "input_hash": g.get("input_hash"), "gruppe": g["gruppe"], "ekstra_best": ekstra_best,
                "roller": [(i, rolle) for rolle in ("ledende", "stoettende", "afvigende") for i in l[rolle]]})
    vecs = embed_fn([_rs_tekst(x) for x in rs_rader] + [_pl_tekst(x) for x in pl_rader]) \
        if (rs_rader or pl_rader) else []
    dim = len(vecs[0]) if vecs else 0
    for x, v in zip(rs_rader, vecs[:len(rs_rader)]):
        x["embedding"] = list(map(float, v))
    for x, v in zip(pl_rader, vecs[len(rs_rader):]):
        x["embedding"] = list(map(float, v))

    stats = {"afgoerelser": 0, "afgoerelser_ikke_i_graf": 0, "retsspoergsmaal": 0, "vedroerer_bestemmelse": 0,
             "henviser_til": 0, "citerer_afgoerelse": 0, "citerer_dom": 0, "dokumenteret_i": 0, "klagertyper": 0,
             "praksislinjer": 0, "praksislinjer_ryddet": 0, "rettelser_anvendt": rettelser_anvendt,
             "baseret_paa": 0, "praksislinjer_vedroerer": 0}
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
            metode = f"llm/{r['model']}"
            # Hent Tekstafsnit én gang pr. afgørelse til DOKUMENTERET_I-sporbarhed for verificerede citater
            chunks: list[tuple[str, str]] = []
            if any(x["citat_verificeret"] for x in rows):
                chunks = [
                    (rec["id"], verify.normaliser(rec["tekst"] or ""))
                    for rec in s.run("MATCH (t:Tekstafsnit {afgoerelse_id: $id}) RETURN t.id AS id, t.tekst AS tekst ORDER BY t.nr",
                                     id=afg_id)
                ]

            def tx(t, r=r, a=a, rows=rows, afg_id=afg_id, metode=metode, chunks=chunks):
                t.run(_SLET_RS, id=afg_id).consume()
                t.run(_SLET_KLAGET, id=afg_id).consume()
                ok = t.run(_AFG, id=afg_id, resume=a["resume"], analyse_udfald=a.get("udfald"),
                           projekttype=a["projekttype"], klagertyper=a["klagertyper"],
                           aendres=a["praksisaendring"]["aendres"], begrundelse=a["praksisaendring"]["begrundelse"],
                           model=r["model"], version=r["prompt_version"]).single()
                if ok is None:
                    return None
                n = {"rs": 0, "best": 0, "cit_afg": 0, "cit_dom": 0, "dok": 0, "kt": 0}
                kt_list = list(dict.fromkeys(k for k in (a.get("klagertyper") or []) if k))
                if kt_list:
                    n["kt"] = t.run(_KLAGET, id=afg_id, typer=kt_list, metode=metode).single()["n"]
                for i in range(0, len(rows), batch_size):
                    part = rows[i:i + batch_size]
                    n["rs"] += t.run(_RS, rows=part).single()["n"]
                    best_rows = [{"id": x["id"], **bi} for x in part for bi in x["best_items"]]
                    nye = [b for b in best_rows if not b["kun_eksisterende"]]
                    eks = [b for b in best_rows if b["kun_eksisterende"]]  # dagældende lov: kun kendte bestemmelser
                    if nye:
                        n["best"] += t.run(_VEDR_BEST, rows=nye).single()["n"]
                    if eks:
                        n["best"] += t.run(_VEDR_BEST_EKS, rows=eks).single()["n"]
                    afg_rows = [{"id": x["id"], "mal": jnr_map[j], "metode": x["metode"]} for x in part for j in x["jnr"]
                                if j in jnr_map and jnr_map[j] != afg_id]
                    ref_rows = [{"id": x["id"], "key": f"jnr:{j}", "metode": x["metode"]} for x in part for j in x["jnr"]
                                if j not in jnr_map]
                    if afg_rows:
                        n["cit_afg"] += t.run(_CIT_AFG, rows=afg_rows).single()["n"]
                    if ref_rows:
                        n["cit_afg"] += t.run(_CIT_REF, rows=ref_rows).single()["n"]
                    dom_rows = [{"id": x["id"], "key": k, "metode": x["metode"]} for x in part for k in x["domme"]]
                    if dom_rows:
                        n["cit_dom"] += t.run(_CIT_DOM, rows=dom_rows).single()["n"]
                    if chunks:
                        dok_rows = [
                            {"id": x["id"], "tid": tid}
                            for x in part if x["citat_verificeret"]
                            for tid in _match_tekstafsnit(x["citat"], chunks)
                        ]
                        if dok_rows:
                            n["dok"] += t.run(_DOK_I, rows=dok_rows).single()["n"]
                return n

            res = s.execute_write(tx)
            if res is None:
                stats["afgoerelser_ikke_i_graf"] += 1
                log.warning("afgørelse %s findes ikke i grafen; analysen springes over", afg_id)
                continue
            stats["afgoerelser"] += 1
            stats["retsspoergsmaal"] += res["rs"]
            stats["vedroerer_bestemmelse"] += res["best"]
            stats["citerer_afgoerelse"] += res["cit_afg"]
            stats["citerer_dom"] += res["cit_dom"]
            stats["henviser_til"] += res["cit_afg"] + res["cit_dom"]
            stats["dokumenteret_i"] += res["dok"]
            stats["klagertyper"] += res["kt"]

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
                b_rows: list[dict[str, str]] = []
                if gr["type"] == "bestemmelse":
                    b_rows.extend({"id": x["id"], "key": gr["key"]} for x in mine)
                elif gr["type"] == "familie":  # alle bestemmelser (på tværs af lovudgaver), som linjens udsagn angår
                    n["v"] += t.run(_PL_VEDR_FAM, rows=[{"id": x["id"]} for x in mine]).single()["n"]
                else:
                    n["v"] += t.run(_PL_VEDR_E, rows=[{"id": x["id"], "navn": gr["key"]} for x in mine]).single()["n"]
                seen_b = {(r["id"], r["key"]) for r in b_rows}
                for x in mine:
                    for bk in x["ekstra_best"]:
                        if (x["id"], bk) not in seen_b:
                            seen_b.add((x["id"], bk))
                            b_rows.append({"id": x["id"], "key": bk})
                if b_rows:
                    n["v"] += t.run(_PL_VEDR_B, rows=b_rows).single()["n"]
                return n

            res = s.execute_write(txp)
            stats["praksislinjer"] += res["pl"]
            stats["baseret_paa"] += res["bp"]
            stats["praksislinjer_vedroerer"] += res["v"]
        if ryd_foraeldede and linjer:
            aktive_gids = [g["id"] for g in linjer]
            ryddet = s.execute_write(
                lambda t: t.run(
                    "MATCH (p:Praksislinje) WHERE (p.gruppe_id IS NULL OR NOT p.gruppe_id IN $aktive) "
                    "AND ($prefix IS NULL OR coalesce(p.gruppe_id, p.id) STARTS WITH $prefix) "
                    "WITH collect(p) AS ps FOREACH (x IN ps | DETACH DELETE x) RETURN size(ps) AS n",
                    aktive=aktive_gids, prefix=ryd_foraeldede if isinstance(ryd_foraeldede, str) else None,
                ).single()["n"]
            )
            stats["praksislinjer_ryddet"] = ryddet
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
