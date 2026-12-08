"""Manuelle rettelser af praksislinjer efter kvalitetskontrol (data/llm/qa/rettelser.json).

Praksislinjerne i data/llm/praksislinjer er rå modeloutput og overskrives, hvis trin 2 køres igen. Rettelser fra
kvalitetskontrollen ligger derfor i en separat fil og lægges oven på ved hver `load-praksis`:

    {"rettelser": [{"id": "pl-…", "vurdering": "korrekt|delvist|forkert", "dato": "2026-12-08",
                    "kilde": "praksislinjer_v3_claude_qa.json", "begrundelse": "…",
                    "felter": {"styrke": "begyndende", "gaeldende_praksis": "… [uuid#rs1] …"}}]}

`felter` kan være tom (linjen er kontrolleret og fundet korrekt). `input_hash` er gruppens fingeraftryk, da linjen blev
kontrolleret: er gruppen syntetiseret igen (nyt input), kan linjerne være omnummereret, så rettelsen springes over
og linjen skal kontrolleres igen (tælles som "foraeldet"). En rettelse afvises (med en advarsel), hvis den
bruger ukendte felter/værdier eller henviser til retsspørgsmål, der ikke er blandt linjens egne kilder.
"""
from __future__ import annotations

import json
import logging
import re
from pathlib import Path
from typing import Any

from .. import config

log = logging.getLogger(__name__)

FIL = config.LLM_DIR / "qa" / "rettelser.json"
TEKSTFELTER = {"titel", "gaeldende_praksis", "udvikling", "aktualitet_begrundelse"}
VAERDIER = {"styrke": {"fast_praksis", "begyndende", "uklar_modstridende", "enkeltstaaende"},
            "aktualitet": {"gaeldende", "usikker", "forladt"}}
VURDERINGER = {"korrekt", "delvist", "forkert"}
_REF = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}#rs\d+")


def laes(fil: Path | str = FIL) -> list[dict[str, Any]]:
    p = Path(fil)
    if not p.exists():
        return []
    return json.loads(p.read_text(encoding="utf-8")).get("rettelser", [])


def fejl_i(r: dict[str, Any], linje: dict[str, Any]) -> list[str]:
    """Hvad er der galt med rettelsen `r` til `linje` (tom liste = i orden)."""
    fejl = []
    if r.get("vurdering") not in VURDERINGER:
        fejl.append(f"ukendt vurdering {r.get('vurdering')!r}")
    kilder = {*linje.get("ledende", []), *linje.get("stoettende", []), *linje.get("afvigende", [])}
    for k, v in (r.get("felter") or {}).items():
        if k in VAERDIER:
            if v not in VAERDIER[k]:
                fejl.append(f"{k}: ugyldig værdi {v!r}")
        elif k in TEKSTFELTER:
            if v is not None and not isinstance(v, str):
                fejl.append(f"{k}: skal være tekst eller null")
            ukendte = sorted(set(_REF.findall(v or "")) - kilder)
            if ukendte:
                fejl.append(f"{k}: henviser til retsspørgsmål uden for linjens kilder: {', '.join(ukendte)}")
        else:
            fejl.append(f"ukendt felt {k!r}")
    return fejl


def anvend(grupper: list[dict[str, Any]], rettelser: list[dict[str, Any]] | None = None) -> dict[str, int]:
    """Læg rettelserne oven på praksislinjerne (in place). Hver kontrolleret linje får `qa` med vurdering mm."""
    rettelser = laes() if rettelser is None else rettelser
    pr_id = {r["id"]: r for r in rettelser if r.get("id")}
    stats = {"kontrolleret": 0, "rettet": 0, "afvist": 0, "ukendt_linje": 0, "foraeldet": 0}
    set_ = set()
    for g in grupper:
        for l in g.get("linjer", []):
            r = pr_id.get(l.get("id"))
            if not r:
                continue
            set_.add(l["id"])
            if r.get("input_hash") and g.get("input_hash") and r["input_hash"] != g["input_hash"]:
                stats["foraeldet"] += 1
                log.warning("rettelse til %s springes over: gruppen er syntetiseret igen siden kontrollen", l["id"])
                continue
            fejl = fejl_i(r, l)
            if fejl:
                stats["afvist"] += 1
                log.warning("rettelse til %s afvist: %s", l["id"], "; ".join(fejl))
                continue
            felter = r.get("felter") or {}
            l.update(felter)
            l["qa"] = {"vurdering": r["vurdering"], "dato": r.get("dato"), "begrundelse": r.get("begrundelse"),
                       "rettet": sorted(felter)}
            stats["kontrolleret"] += 1
            stats["rettet"] += bool(felter)
    stats["ukendt_linje"] = len(set(pr_id) - set_)
    if stats["ukendt_linje"]:
        log.warning("%d rettelser til praksislinjer, der ikke findes (længere)", stats["ukendt_linje"])
    return stats


_SET_GRAF = """
UNWIND $rows AS row
MATCH (p:Praksislinje {id: row.id})
SET p += row.felter, p.qa = row.qa
WITH p, row
CALL (p, row) { WITH p, row WHERE row.embedding IS NOT NULL
  CALL db.create.setNodeVectorProperty(p, 'embedding', row.embedding) }
RETURN count(p) AS n"""


def anvend_i_graf(uri: str | None = None, user: str | None = None, password: str | None = None,
                  database: str | None = None) -> dict[str, int]:
    """Læg rettelserne direkte på Praksislinje-noderne i en graf, der allerede er indlæst (uden at køre hele
    load-praksis igen). Linjer med ændret titel/gældende praksis får ny embedding."""
    from neo4j import GraphDatabase

    from . import run

    grupper = run.laes_praksislinjer()
    stats = anvend(grupper)
    rows = []
    for g in grupper:
        for l in g["linjer"]:
            if l.get("qa"):
                felter = {k: l[k] for k in l["qa"]["rettet"]}
                rows.append({"id": l["id"], "felter": felter, "qa": json.dumps(l["qa"], ensure_ascii=False),
                             "tekst": f"{l['titel']}\n{l['gaeldende_praksis']}"
                             if {"titel", "gaeldende_praksis"} & set(felter) else None})
    tekster = [r["tekst"] for r in rows if r["tekst"]]
    if tekster:
        from ..search.embed import embed_passages
        vecs = iter(embed_passages(tekster))
        for r in rows:
            r["embedding"] = list(map(float, next(vecs))) if r["tekst"] else None
    for r in rows:
        r.pop("tekst")
        r.setdefault("embedding", None)
    drv = GraphDatabase.driver(uri or config.NEO4J_URI, auth=(user or config.NEO4J_USER, password or config.NEO4J_PASSWORD))
    with drv, drv.session(database=database or config.NEO4J_DATABASE) as s:
        stats["i_graf"] = s.run(_SET_GRAF, rows=rows).single()["n"]
    return stats
