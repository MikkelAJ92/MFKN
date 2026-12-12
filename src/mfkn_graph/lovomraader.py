"""Oversigt over portalens lovområder: antal afgørelser og overlap med de lovområder, der er i scope.

Bruges til at vælge, hvilke lovområder der skal hentes ind næste gang (se docs/UDVIDELSE.md).

- ``GET /api/sitesettings`` → alle lovområder (``topics``).
- ``POST /api/search`` med ét lovområde og ``size=1`` → ``totalCount`` og nyeste afgørelse.
- Flere kategorier i samme søgning er AND, så overlap med et lovområde i scope er
  ``totalCount`` for søgningen [nyt, i_scope]. En afgørelse i to scope-områder tælles to gange
  i summen; ``overlap_max`` er derfor en nedre grænse for det reelle overlap.
"""
from __future__ import annotations

import json
from pathlib import Path

from . import config
from .scrape import Fetcher


def _search(f: Fetcher, cats: list[tuple[str, str]], size: int = 1) -> dict:
    body = {
        "categories": [{"id": i, "title": t} for i, t in cats],
        "query": "",
        "sort": "Descending",
        "types": ["ruling"],
        "skip": 0,
        "size": size,
    }
    return f.request("POST", config.API_URL + "/search", json=body)


def topics(f: Fetcher) -> list[tuple[str, str]]:
    d = f.request("GET", config.API_URL + "/sitesettings")
    return [(t["id"], t["title"]) for t in d.get("topics", [])]


def oversigt(fetcher: Fetcher | None = None, overlap: bool = True) -> list[dict]:
    """Én række pr. lovområde, sorteret efter antal (størst først)."""
    f = fetcher or Fetcher()
    scope = list(config.LOVOMRAADER.items())
    rows = []
    for tid, navn in topics(f):
        res = _search(f, [(tid, navn)])
        pubs = res.get("publications") or []
        row = {
            "id": tid,
            "navn": navn,
            "i_scope": tid in config.LOVOMRAADER,
            "antal": res.get("totalCount", 0),
            "nyeste": (pubs[0].get("date") or "")[:10] if pubs else None,
        }
        if overlap and not row["i_scope"] and row["antal"]:
            ov = {s_navn: _search(f, [(tid, navn), (sid, s_navn)], size=0).get("totalCount", 0)
                  for sid, s_navn in scope}
            row["overlap"] = ov
            row["overlap_max"] = max(ov.values(), default=0)
        rows.append(row)
    rows.sort(key=lambda r: (-r["antal"], r["navn"]))
    return rows


def format_oversigt(rows: list[dict]) -> str:
    scope_navne = list(config.LOVOMRAADER.values())
    kort = {n: "".join(w[0] for w in n.replace("-", " ").split()[:3]).upper() for n in scope_navne}
    head = "| Lovområde | I scope | Antal | Nyeste | " + " | ".join(f"∩ {kort[n]}" for n in scope_navne) + " |"
    lines = [head, "|" + "---|" * (4 + len(scope_navne))]
    for r in rows:
        ov = r.get("overlap") or {}
        cells = [str(ov.get(n, "")) if ov else "" for n in scope_navne]
        lines.append(f"| {r['navn']} | {'ja' if r['i_scope'] else ''} | {r['antal']} | {r['nyeste'] or ''} | "
                     + " | ".join(cells) + " |")
    lines.append("")
    lines.append("∩ = antal afgørelser, der også ligger i det pågældende scope-område. "
                 + ", ".join(f"{v} = {k}" for k, v in kort.items()))
    return "\n".join(lines)


def gem(rows: list[dict], path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
    return path
