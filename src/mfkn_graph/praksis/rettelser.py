"""Manuelle QA-rettelser og kontrolstatus for praksislinjer (`data/llm/qa/rettelser.json`).

Lægges på ved `mfkn-graph load-praksis`, uden at ændre de rå LLM-filer i `data/llm/praksislinjer/`.
Hvis en praksislinje senere er genkørt med nyt `input_hash`, markeres kontrollen som `foraeldet_kontrol`
i stedet for at overskrive den nye syntese med forældede tekstrettelser.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

from . import llm

TILLADTE_FELTER = frozenset({
    "titel",
    "gaeldende_praksis",
    "udvikling",
    "styrke",
    "aktualitet",
    "aktualitet_begrundelse",
})


def rettelser_fil() -> Path:
    return llm.llm_dir("qa", "rettelser.json")


def laes_rettelser(path: str | Path | None = None) -> dict[str, dict[str, Any]]:
    """Læs `qa/rettelser.json` -> {praksislinje_id: rettelsesrecord}."""
    p = Path(path) if path is not None else rettelser_fil()
    data = llm.laes_json(p)
    if not data:
        return {}
    items = data.get("rettelser") if isinstance(data, dict) else data
    if isinstance(items, dict):
        return {k: v for k, v in items.items() if isinstance(v, dict)}
    if isinstance(items, list):
        return {r["id"]: r for r in items if isinstance(r, dict) and r.get("id")}
    return {}


def anvend_rettelse(
    linje: dict[str, Any],
    rettelse: dict[str, Any] | None,
    gruppe_input_hash: str | None = None,
) -> tuple[dict[str, Any], bool]:
    """Returnér (beriget kopi af linje med kontrol_*-felter, om rettelsesfelter blev anvendt)."""
    out = dict(linje)
    if not rettelse:
        out.setdefault("kontrol_status", "ukontrolleret")
        out.setdefault("kontrol_dato", None)
        out.setdefault("kontrol_kilde", None)
        out.setdefault("kontrol_begrundelse", None)
        return out, False

    ret_hash = rettelse.get("input_hash")
    if ret_hash and gruppe_input_hash and ret_hash != gruppe_input_hash:
        out["kontrol_status"] = "foraeldet_kontrol"
        out["kontrol_dato"] = rettelse.get("dato")
        out["kontrol_kilde"] = rettelse.get("kilde")
        out["kontrol_begrundelse"] = rettelse.get("begrundelse")
        return out, False

    felter = rettelse.get("felter") or {}
    anvendt = False
    for k, v in felter.items():
        if k in TILLADTE_FELTER:
            out[k] = v
            anvendt = True
    out["kontrol_status"] = "rettet" if anvendt else ("bekraeftet" if rettelse.get("vurdering") == "korrekt" else "kontrolleret")
    out["kontrol_dato"] = rettelse.get("dato")
    out["kontrol_kilde"] = rettelse.get("kilde")
    out["kontrol_begrundelse"] = rettelse.get("begrundelse")
    return out, anvendt
