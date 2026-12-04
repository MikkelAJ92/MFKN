"""Fælles formattering: ens, kompakte afgørelsesobjekter på tværs af alle værktøjer."""
from __future__ import annotations

import re
from typing import Any

__all__ = ["AFG_KORT_RETURN", "afg_kort", "afkort", "snippet"]

#: Cypher-projektion: forudsætter at `a` (:Afgoerelse) er bundet. Bruges efter RETURN/WITH.
#: Giver præcis de felter afg_kort() forventer. Kun faste mønstre — intet brugerinput.
AFG_KORT_RETURN = """a.id AS id, a.jnr AS jnr, a.dato AS dato, a.titel AS titel, a.url AS url,
  [(a)-[:HAR_UDFALD]->(u:Udfald) | u.navn] AS udfald,
  [(a)-[:PAAKLAGET_AFGOERELSE_FRA]->(m:Myndighed) | m.navn] AS paaklaget_myndighed,
  [(a)-[:I_LOVOMRAADE]->(l:Lovomraade) | l.navn] AS lovomraader"""

TITEL_MAX = 180


def afkort(s: Any, n: int = 300) -> str | None:
    """Afkort tekst ved ordgrænse (med '…')."""
    if s is None:
        return None
    s = re.sub(r"\s+", " ", str(s)).strip()
    if len(s) <= n:
        return s
    cut = s[:n].rsplit(" ", 1)[0] if " " in s[:n] else s[:n]
    return cut.rstrip(" ,;:") + "…"


def _unique(xs) -> list:
    seen, out = set(), []
    for x in xs or []:
        if x is not None and x not in seen:
            seen.add(x)
            out.append(x)
    return out


def _iso(d: Any) -> str | None:
    if d is None:
        return None
    if hasattr(d, "isoformat"):
        return d.isoformat()[:10]
    if hasattr(d, "iso_format"):
        return d.iso_format()[:10]
    return str(d)[:10]


def afg_kort(record: dict[str, Any], **ekstra: Any) -> dict[str, Any]:
    """Rå række (fra AFG_KORT_RETURN) -> kompakt afgørelsesobjekt.

    `{id, jnr, dato, titel, udfald[], paaklaget_myndighed[], lovomraader[], url}` samt evt. ekstra felter.
    """
    jnr = record.get("jnr")
    if isinstance(jnr, (list, tuple)):
        jnr = ", ".join(str(j) for j in jnr)
    out = {
        "id": record.get("id"),
        "jnr": jnr,
        "dato": _iso(record.get("dato")),
        "titel": afkort(record.get("titel"), TITEL_MAX),
        "udfald": _unique(record.get("udfald")),
        "paaklaget_myndighed": _unique(record.get("paaklaget_myndighed")),
        "lovomraader": _unique(record.get("lovomraader")),
        "url": record.get("url"),
    }
    for k, v in ekstra.items():
        if v is not None:
            out[k] = v
    return out


_ORD = re.compile(r"[\wæøåÆØÅ]{3,}")


def snippet(tekst: str | None, termer: list[str], bredde: int = 260) -> str | None:
    """Uddrag omkring første forekomst af en søgeterm (prefiks-match, så bøjninger rammes)."""
    if not tekst:
        return None
    pats = []
    for t in sorted({t.lower() for t in termer if len(t) >= 3}, key=len, reverse=True):
        stamme = t[: max(4, len(t) - 2)]
        pats.append(re.escape(stamme))
    pos = None
    if pats:
        m = re.search("|".join(pats), tekst, flags=re.I)
        if m:
            pos = m.start()
    if pos is None:
        return afkort(tekst, bredde)
    start = max(0, pos - bredde // 3)
    slut = min(len(tekst), start + bredde)
    s = re.sub(r"\s+", " ", tekst[start:slut]).strip()
    return ("…" if start > 0 else "") + s + ("…" if slut < len(tekst) else "")
