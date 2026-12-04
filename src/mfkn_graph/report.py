"""Dækningsrapport over data/extracted: hvor stor en andel af afgørelserne fik hvert felt udfyldt."""
from __future__ import annotations

import json
from collections import Counter, defaultdict
from pathlib import Path

from . import config

FELTER = [
    "hjemmel", "bestemmelser", "retsakter", "udgaver", "paaklagede", "udfald",
    "emner", "domme", "afgoerelsesreferencer", "omraader", "kommuner",
]


def _periode(dato: str | None) -> str:
    if not dato:
        return "ukendt"
    aar = int(dato[:4])
    if aar < 2011:
        return "før 2011"
    if aar < 2016:
        return "2011-2015"
    return "2016→"


def stats(path: Path = config.EXTRACTED_DIR) -> dict:
    n_per: Counter[str] = Counter()
    har: dict[str, Counter[str]] = defaultdict(Counter)
    top: dict[str, Counter[str]] = defaultdict(Counter)
    for p in Path(path).glob("*.json"):
        d = json.loads(p.read_text(encoding="utf-8"))
        per = _periode(d["afgoerelse"]["dato"])
        n_per[per] += 1
        for f in FELTER:
            if d.get(f):
                har[f][per] += 1
        for k in ("klagegebyr_tilbagebetales", "afgjort_af"):
            if d["afgoerelse"].get(k) is not None:
                har[k][per] += 1
        for u in d["udfald"]:
            top["udfald"][u["navn"]] += 1
        for e in d["emner"]:
            top["emner"][e["navn"]] += 1
        for pk in d["paaklagede"]:
            top["myndigheder"][pk["myndighed"]["navn"]] += 1
        for h in d["hjemmel"]:
            top["hjemmel"][f'{h["retsakt_key"]} § {h["paragraf"]}'] += 1
        for dm in d["domme"]:
            top["domme"][dm["key"]] += 1
    return {"antal": dict(n_per), "dækning": {k: dict(v) for k, v in har.items()},
            "top": {k: v.most_common(10) for k, v in top.items()}}


def format_stats(s: dict) -> str:
    perioder = ["før 2011", "2011-2015", "2016→"]
    total = sum(s["antal"].values())
    lines = [f"Afgørelser i alt: {total}  " + "  ".join(f"{p}: {s['antal'].get(p, 0)}" for p in perioder), ""]
    lines.append(f"{'felt':28}" + "".join(f"{p:>12}" for p in perioder))
    for f, per in s["dækning"].items():
        row = ""
        for p in perioder:
            n = s["antal"].get(p, 0)
            row += f"{(100 * per.get(p, 0) / n if n else 0):11.0f}%"
        lines.append(f"{f:28}{row}")
    for k, items in s["top"].items():
        lines.append(f"\nTop {k}:")
        lines += [f"  {n:6}  {navn}" for navn, n in items]
    return "\n".join(lines)
