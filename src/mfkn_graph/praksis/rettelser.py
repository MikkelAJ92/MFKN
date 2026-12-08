"""Manuelle rettelser af praksislinjer efter kvalitetskontrol (data/llm/qa/rettelser.json).

Praksislinjerne i data/llm/praksislinjer er rå modeloutput og overskrives, hvis trin 2 køres igen. Rettelser fra
kvalitetskontrollen ligger derfor i en separat fil og lægges oven på ved hver `load-praksis`:

    {"rettelser": [{"id": "pl-…", "vurdering": "korrekt|delvist|forkert", "dato": "2026-12-08",
                    "kilde": "praksislinjer_v3_claude_qa.json", "begrundelse": "…",
                    "felter": {"styrke": "begyndende", "gaeldende_praksis": "… [uuid#rs1] …"}}]}

`felter` kan være tom (linjen er kontrolleret og fundet korrekt). En rettelse afvises (med en advarsel), hvis den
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
    stats = {"kontrolleret": 0, "rettet": 0, "afvist": 0, "ukendt_linje": 0}
    set_ = set()
    for g in grupper:
        for l in g.get("linjer", []):
            r = pr_id.get(l.get("id"))
            if not r:
                continue
            set_.add(l["id"])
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
