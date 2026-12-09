"""Byg LLM-input pr. afgørelse fra Neo4j (read-only): metadata + indledning + (afkortet) klagen + nævnets vurdering.

Indledning og nævnets vurdering afkortes aldrig. Vurderingen er alle afsnit under de hovedoverskrifter, der rummer
`naevnets_vurdering` (et underafsnit som "3.2 Nævnets bemærkninger" kan være typet `bemaerkninger`/`retsgrundlag`, men
hører med). Mangler afgørelsen sektionen, eller kommer sagsfremstilling/klage efter vurderingen (ældre afgørelser, hvor
"Afgørelse" står øverst og begrundelsen længere nede), bruges hele `Afgoerelse.tekst`. Sektionen `klagen` medsendes
afkortet (højst `KLAGEN_MAX_TEGN` tegn) udelukkende som kontekst til bl.a. `klagertyper` — den indgår IKKE i
`kilde_tekst`, så citat-verifikation sikrer, at citater kun kommer fra indledningen eller nævnets egen vurdering.
`kilde_tekst` er præcis den tekst modellen får at se som afgørelsestekst (uden metadata og klage-kontekst).
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Iterable

from ..tools import db

INDLEDNING = "afgoerelse"
KLAGEN = "klagen"
VURDERING = "naevnets_vurdering"
# Sektionstyper, der ikke må komme efter vurderingen; gør de det, er sektioneringen ikke til at stole på.
SAGSFREMSTILLING = ("klagen", "sagens_oplysninger", "bemaerkninger")
KLAGEN_MAX_TEGN = 2500


@dataclass
class AnalyseInput:
    id: str
    metadata: dict[str, Any]
    indledning: str
    vurdering: str  # "" når fallback bruges
    fuld_tekst: bool = False  # True: hele teksten sendt (ingen vurderingssektioner)
    sektioner: list[dict[str, str]] = field(default_factory=list)  # [{overskrift, tekst}] for vurderingen
    klagen: str = ""  # afkortet klageafsnit (til klagertype/kontekst; indgår ikke i kilde_tekst)

    @property
    def kilde_tekst(self) -> str:
        """Alt hvad modellen kan citere fra (indledning + nævnets vurdering — aldrig klagerens anbringender)."""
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
MATCH (t:Tekstafsnit) WHERE t.afgoerelse_id IN $ids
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


def _top(overskrift: str | None) -> str:
    return (overskrift or "").split(" > ")[0].strip()


def vurderings_chunks(chunks: list[dict[str, Any]]) -> list[dict[str, Any]] | None:
    """Chunks (sorteret på nr) der udgør nævnets vurdering, eller None hvis hele teksten skal bruges.

    Alle chunks under en hovedoverskrift med mindst én `naevnets_vurdering`-chunk tages med, uanset deres egen type.
    None når der ingen vurdering er, eller når sagsfremstilling/klage/bemærkninger under en anden hovedoverskrift
    kommer efter vurderingens start (sektioneringen har så fejlet, typisk ældre afgørelser).
    """
    v = [c for c in chunks if c["sektionstype"] == VURDERING]
    if not v:
        return None
    toppe = {_top(c["overskrift"]) for c in v} - {""}
    start = min(c["nr"] for c in v)
    if any(c["nr"] > start and c["sektionstype"] in SAGSFREMSTILLING and _top(c["overskrift"]) not in toppe
           for c in chunks):
        return None
    return [c for c in chunks if c["sektionstype"] != INDLEDNING
            and (c["sektionstype"] == VURDERING or (c["nr"] > start and _top(c["overskrift"]) in toppe))]


def _afkort(tekst: str, maks: int) -> str:
    if len(tekst) <= maks:
        return tekst
    cut = tekst.rfind("\n\n", 0, maks)
    if cut < maks // 2:
        cut = tekst.rfind(" ", 0, maks)
    if cut < maks // 2:
        cut = maks
    return tekst[:cut].rstrip() + "\n[…]"


def byg_input(meta: dict[str, Any], chunks: list[dict[str, Any]]) -> AnalyseInput:
    """Rent (uden DB): metadata-række + Tekstafsnit-rækker -> AnalyseInput."""
    chunks = sorted(chunks, key=lambda c: c["nr"])
    intro = saml_chunks([c for c in chunks if c["sektionstype"] == INDLEDNING])
    vurd_chunks = vurderings_chunks(chunks)
    vurd = saml_chunks(vurd_chunks) if vurd_chunks is not None else []
    kl = saml_chunks([c for c in chunks if c["sektionstype"] == KLAGEN])
    m = {k: meta.get(k) for k in ("titel", "dato", "jnr", "url", "udsteder", "afgjort_af", "lovomraader", "hjemmel",
                                  "udfald", "paaklagede", "emner")}
    m["dato"] = str(m["dato"])[:10] if m["dato"] else None
    if vurd:
        kl_tekst = "\n\n".join((f"{s['overskrift']}\n" if s["overskrift"] else "") + s["tekst"] for s in kl)
        return AnalyseInput(id=meta["id"], metadata=m, indledning="\n\n".join(s["tekst"] for s in intro),
                            vurdering="\n\n".join((f"{s['overskrift']}\n" if s["overskrift"] else "") + s["tekst"] for s in vurd),
                            sektioner=vurd, klagen=_afkort(kl_tekst, KLAGEN_MAX_TEGN) if kl_tekst else "")
    return AnalyseInput(id=meta["id"], metadata=m, indledning=(meta.get("tekst") or "").strip(), vurdering="",
                        fuld_tekst=True)


def byg_inputs(ids: list[str], chunk_size: int = 150) -> dict[str, AnalyseInput]:
    """Hent og byg input for en liste afgørelses-id'er (manglende id'er udelades)."""
    res: dict[str, AnalyseInput] = {}
    for i in range(0, len(ids), chunk_size):
        part = ids[i:i + chunk_size]
        metas = {r["id"]: r for r in db.read(_META, ids=part)}
        by: dict[str, list[dict]] = {}
        for r in db.read(_CHUNKS, ids=part):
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
