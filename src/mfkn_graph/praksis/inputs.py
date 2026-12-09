"""Byg LLM-input pr. afgørelse fra Neo4j (read-only): metadata + indledning + nævnets vurdering.

Intet afkortes. Mangler afgørelsen sektionen `naevnets_vurdering` (ældre afgørelser, eller ingen Tekstafsnit), bruges
hele `Afgoerelse.tekst`. `kilde_tekst` er præcis den tekst modellen får at se (uden metadata) og bruges til
citat-verifikation.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Iterable

from ..tools import db

INDLEDNING = "afgoerelse"
VURDERING = "naevnets_vurdering"


@dataclass
class AnalyseInput:
    id: str
    metadata: dict[str, Any]
    indledning: str
    vurdering: str  # "" når fallback bruges
    fuld_tekst: bool = False  # True: hele teksten sendt (ingen vurderingssektioner)
    sektioner: list[dict[str, str]] = field(default_factory=list)  # [{overskrift, tekst}] for vurderingen

    @property
    def kilde_tekst(self) -> str:
        """Alt hvad modellen kan citere fra."""
        return "\n\n".join(x for x in (self.indledning, self.vurdering) if x)

    @property
    def jnr(self) -> str:
        return ", ".join(self.metadata.get("jnr") or [])


_META = """
MATCH (a:Afgoerelse) WHERE a.id IN $ids
RETURN a.id AS id, a.titel AS titel, a.dato AS dato, a.jnr AS jnr, a.url AS url, a.udsteder AS udsteder,
  a.afgjort_af AS afgjort_af, a.tekst AS tekst,
  [(a)-[:I_LOVOMRAADE]->(l:Lovomraade) | l.navn] AS lovomraader,
  [(a)-[r:HAR_HJEMMEL]->(b:Bestemmelse) | {bestemmelse: b.label, stk: r.stk, nr: r.nr}] AS hjemmel,
  [(a)-[:HAR_UDFALD]->(u:Udfald) | u.navn] AS udfald,
  [(a)-[r:PAAKLAGET_AFGOERELSE_FRA]->(m:Myndighed) | {myndighed: m.navn, dato: r.dato, datoer: r.datoer, emne: r.emne, emner: r.emner}] AS paaklagede,
  [(a)-[:HAR_EMNE]->(e:Emne) | e.navn] AS emner
"""
_CHUNKS = """
MATCH (t:Tekstafsnit) WHERE t.afgoerelse_id IN $ids AND t.sektionstype IN $typer
RETURN t.afgoerelse_id AS afg, t.nr AS nr, t.overskrift AS overskrift, t.sektionstype AS sektionstype, t.tekst AS tekst
ORDER BY t.afgoerelse_id, t.nr
"""


def _paras(tekst: str) -> list[str]:
    return [p.strip() for p in re.split(r"\n\s*\n", tekst or "") if p.strip()]


def saml_chunks(chunks: Iterable[dict[str, Any]]) -> list[dict[str, str]]:
    """Chunks (i nr-rækkefølge) -> [{overskrift, tekst}] uden overlap-afsnit.

    Chunking overlapper med op til ét afsnit mellem naboer; et afsnit der gentager sidste afsnit i forrige chunk
    fjernes. Chunks med samme overskrift samles til ét afsnit.
    """
    out: list[dict[str, Any]] = []
    prev: list[str] = []
    for c in chunks:
        ps = _paras(c.get("tekst") or "")
        for k in (3, 2, 1):
            if len(ps) > k - 1 and len(prev) >= k and prev[-k:] == ps[:k]:
                ps = ps[k:]
                break
        if not ps:
            continue
        prev = _paras(c.get("tekst") or "") or prev
        o = c.get("overskrift") or ""
        if out and out[-1]["overskrift"] == o:
            out[-1]["_p"].extend(ps)
        else:
            out.append({"overskrift": o, "_p": list(ps)})
    return [{"overskrift": s["overskrift"], "tekst": "\n\n".join(s["_p"])} for s in out]


def byg_input(meta: dict[str, Any], chunks: list[dict[str, Any]]) -> AnalyseInput:
    """Rent (uden DB): metadata-række + Tekstafsnit-rækker -> AnalyseInput."""
    intro = saml_chunks([c for c in chunks if c["sektionstype"] == INDLEDNING])
    vurd = saml_chunks([c for c in chunks if c["sektionstype"] == VURDERING])
    m = {k: meta.get(k) for k in ("titel", "dato", "jnr", "url", "udsteder", "afgjort_af", "lovomraader", "hjemmel",
                                  "udfald", "paaklagede", "emner")}
    m["dato"] = str(m["dato"])[:10] if m["dato"] else None
    if vurd:
        return AnalyseInput(id=meta["id"], metadata=m, indledning="\n\n".join(s["tekst"] for s in intro),
                            vurdering="\n\n".join((f"{s['overskrift']}\n" if s["overskrift"] else "") + s["tekst"] for s in vurd),
                            sektioner=vurd)
    return AnalyseInput(id=meta["id"], metadata=m, indledning=(meta.get("tekst") or "").strip(), vurdering="",
                        fuld_tekst=True)


def byg_inputs(ids: list[str], chunk_size: int = 150) -> dict[str, AnalyseInput]:
    """Hent og byg input for en liste afgørelses-id'er (manglende id'er udelades)."""
    res: dict[str, AnalyseInput] = {}
    for i in range(0, len(ids), chunk_size):
        part = ids[i:i + chunk_size]
        metas = {r["id"]: r for r in db.read(_META, ids=part)}
        by: dict[str, list[dict]] = {}
        for r in db.read(_CHUNKS, ids=part, typer=[INDLEDNING, VURDERING]):
            by.setdefault(r["afg"], []).append(r)
        for id_ in part:
            if id_ in metas:
                res[id_] = byg_input(metas[id_], by.get(id_, []))
    return res


def byg_input_for(afg_id: str) -> AnalyseInput:
    r = byg_inputs([afg_id])
    if afg_id not in r:
        raise KeyError(f"Ingen afgørelse med id {afg_id}")
    return r[afg_id]


def alle_afgoerelser() -> list[dict[str, Any]]:
    """id, jnr, dato, lovområder, udfald, tekstlængde for alle afgørelser (til pilotudtræk og estimat)."""
    return db.read("""
        MATCH (a:Afgoerelse)
        RETURN a.id AS id, a.jnr AS jnr, a.dato AS dato, size(a.tekst) AS tegn,
          [(a)-[:I_LOVOMRAADE]->(l:Lovomraade) | l.navn] AS lovomraader,
          [(a)-[:HAR_UDFALD]->(u:Udfald) | u.navn] AS udfald
        ORDER BY a.id""")
