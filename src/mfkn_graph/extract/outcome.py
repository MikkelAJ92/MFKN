"""Udfald, klagegebyr og hvem der traf afgørelsen (DESIGN.md §4.3, §6)."""
from __future__ import annotations

import re
from typing import Literal

from ..models import UdfaldRef
from ..parse import ParsedDoc
from . import vocab

_NAEVN = vocab.NAEVN_RX

_TITEL_RX = {
    u.navn: (
        [re.compile(p, re.IGNORECASE) for p in u.titel],
        [re.compile(p, re.IGNORECASE | re.DOTALL) for p in u.verbum],
    )
    for u in vocab.UDFALD
}


def _is_modern(doc: ParsedDoc) -> bool:
    return any("har truffet afgørelse" in p for p in doc.indledning[:3])


def _udfald_fra_titel(titel: str) -> list[tuple[int, str, str]]:
    """Returnerer (position, navn, raw) for udfald fundet i titlen."""
    work = titel or ""
    hits: list[tuple[int, str, str]] = []
    for u in vocab.UDFALD:
        if not u.titel:
            continue
        for rx in _TITEL_RX[u.navn][0]:
            for m in list(rx.finditer(work)):
                s, e = m.span()
                prefix = work[:s]
                # Er matchet ved titlens/linjens start (efter evt. mellemrum) ?
                at_start = re.search(r"(?:^|\n)\s*$", prefix) is not None
                after_og = re.search(r"\bog\s+$", prefix) is not None or re.search(r",\s*$", prefix) is not None
                if not (at_start or (u.midt_i_titel and after_og)):
                    continue
                if u.navn == "Medhold" and re.search(r"ikke\s+$", prefix, re.IGNORECASE):
                    continue
                hits.append((s, u.navn, m.group(0).strip()))
                # forbrug den matchede tekst så mere generelle mønstre ikke genmatcher
                work = work[:s] + " " * (e - s) + work[e:]
    hits.sort()
    return hits


def _sentences(paras: list[str]) -> list[str]:
    out = []
    for p in paras:
        out.extend(s for s in re.split(r"(?<=[.!?])\s+(?=[A-ZÆØÅ])", p) if s.strip())
    return out


_PRE = re.compile(r"^" + vocab.SAETNINGSSTART_RX + r"(?:" + _NAEVN + r"\b\s*(?:\([^)]*\)\s*)?)?")
_VERBSTART = re.compile(r"^(?:ophæv|stadfæst|ændr|hjemvis|giv|gav|kan\s|afvis|genopt|meddel|tillægg|tiltræd|nægt|henlæg|imødekom|erklær|realitetsbehandler|tager)")


def _udfald_fra_verber(doc: ParsedDoc, moderne: bool) -> list[tuple[str, str]]:
    """(navn, raw) fra nævnets afgørelsessætninger."""
    if moderne:
        paras = [p for p in doc.indledning[:10] if re.match(rf"^{vocab.NAEVN_VERB_RX}", p)]
    else:
        paras = [a.tekst for a in doc.afsnit if a.type != "h"]
    out: list[tuple[str, str]] = []
    for sent in _sentences(paras):
        pm = _PRE.match(sent)
        head = sent[pm.end():] if pm else sent
        if not _VERBSTART.match(head):
            continue
        for u in vocab.UDFALD:
            hit = None
            for rx in _TITEL_RX[u.navn][1]:
                hit = rx.match(head)
                if hit:
                    break
            if hit:
                out.append((u.navn, hit.group(0)[:200].strip()))
                break  # kun første matchende udfald pr. sætning
    return out


_BETINGET = re.compile(r"\b(?:bør|skal|måtte|ville|påstand\w*|anfører|gør\s+gældende|mener|kræver|ønsker|anmoder|hævder|forventer|vil)\b", re.IGNORECASE)
_PASSIV_RX = [(n, re.compile(p, re.IGNORECASE)) for n, p in vocab.UDFALD_PASSIV]


def _slutafsnit(doc: ParsedDoc) -> list[str]:
    """Afsluttende afsnit + afsnit efter en 'Afgørelse'/'Konklusion'-overskrift (ældre afgørelser)."""
    out: list[str] = []
    afs = doc.afsnit
    for i, a in enumerate(afs):
        if a.type == "h" and re.search(r"afgørelse|konklusion|resultat|afslutning", a.tekst, re.IGNORECASE):
            out.extend(x.tekst for x in afs[i + 1:i + 4] if x.type != "h")
    out.extend(a.tekst for a in afs[-8:] if a.type != "h")
    return out


_SUBJEKT = re.compile(r"^(?:Klagen|Sagen|Afgørelsen|Godkendelsen|Miljøgodkendelsen|Tilladelsen|Påbuddet|Deres\s+klage|Kommunens\s+afgørelse|Amtets\s+afgørelse|På\s+denne\s+baggrund|Herefter|Med\s+disse\s+bemærkninger)\b")


def _udfald_passiv(doc: ParsedDoc) -> list[tuple[str, str]]:
    found: list[tuple[str, str]] = []
    slut = _slutafsnit(doc)
    slut_set = set(slut)
    kandidater = list(slut) + [
        a.tekst for a in doc.afsnit if a.type != "h" and len(a.tekst) <= 250 and a.tekst not in slut_set and _SUBJEKT.match(a.tekst)
    ]
    for para in kandidater:
        for p in _sentences([para]):
            if len(p) > 300:
                continue
            for navn, rx in _PASSIV_RX:
                m = rx.search(p)
                if m and not _BETINGET.search(p[: m.start()]):
                    found.append((navn, p[max(0, m.start() - 20): m.end()].strip()[:200]))
                    break
    return found


_SAMMENSLAA = (
    (("Ophævelse", "Hjemvisning"), "Ophævelse og hjemvisning"),
    (("Stadfæstelse", "Ændring"), "Stadfæstelse med ændring"),
)


def _finalize(items: list[tuple[str, str]]) -> list[UdfaldRef]:
    for dele, samlet in _SAMMENSLAA:
        navne = [n for n, _ in items]
        if all(d in navne for d in dele) and samlet not in navne:
            raws = [r for n, r in items if n in dele]
            items = [(n, r) for n, r in items if n not in dele] + [(samlet, " … ".join(raws)[:200])]
    names = {n for n, _ in items}
    drop: set[str] = set()
    for dom, svage in vocab.UDFALD_DOMINERER.items():
        if dom in names:
            drop.update(svage)
    seen: set[str] = set()
    res: list[UdfaldRef] = []
    for navn, raw in items:
        if navn in drop or navn in seen:
            continue
        seen.add(navn)
        res.append(UdfaldRef(navn=navn, raw=raw))
    return res


def extract_udfald(doc: ParsedDoc, titel: str) -> list[UdfaldRef]:
    """Udfald: primært fra titel, sekundært fra verber i afgørelsessætningerne."""
    moderne = _is_modern(doc)
    items: list[tuple[str, str]] = [(n, r) for _, n, r in _udfald_fra_titel(titel)]
    verber = _udfald_fra_verber(doc, moderne)
    if not moderne or not verber:
        verber = verber + _udfald_passiv(doc)
    title_names = {n for n, _ in items}
    # verber kan præcisere (fx Stadfæstelse → Stadfæstelse med ændring) eller tilføje flere udfald
    for navn, raw in verber:
        if navn in title_names:
            continue
        items.append((navn, raw))
    res = _finalize(items)
    if res:
        # medhold/afslag-kombination: "Ikke medhold" + "Medhold" skal ikke forekomme samtidig pga. "ikke"
        return res
    if moderne:
        raw = (doc.indledning[1] if len(doc.indledning) > 1 else doc.indledning[0])[:200]
        return [UdfaldRef(navn="Andet", raw=raw)]
    return []


# ---------------------------------------------------------------------------
# Klagegebyr
# ---------------------------------------------------------------------------

_GEBYR_SETN = re.compile(r"[^.]*gebyr[^.]*(?:\.|$)", re.IGNORECASE)
_REFUND = re.compile(r"(?:tilbagebetal|returner|refunder|tilbagebetaler)\w*", re.IGNORECASE)


def _gebyr_i_afsnit(p: str) -> bool | None:
    for m in _GEBYR_SETN.finditer(p):
        sent = m.group(0)
        r = _REFUND.search(sent)
        if not r or re.search(r"gebyrbekendtgørelse", sent, re.IGNORECASE) and not re.search(r"klagegebyr", sent, re.IGNORECASE):
            continue
        if re.search(r"\bdelvist\b|\bdelvis\b", sent, re.IGNORECASE):
            return None
        after = sent[r.end():]
        before = sent[: r.start()]
        # "tilbagebetales ikke" / "tilbagebetales ikke" / "tilbagebetaler ikke klagegebyret"
        if re.match(r"\s*(?:\w+\s+){0,2}?ikke\b", after, re.IGNORECASE) or re.search(r"\bikke\s+$", before, re.IGNORECASE):
            return False
        return True
    return None


def extract_klagegebyr(doc: ParsedDoc) -> bool | None:
    """True hvis klagegebyret tilbagebetales, False hvis ikke, ellers None."""
    for source in (doc.indledning[:12], [a.tekst for a in doc.afsnit if a.type != "h"][:60]):
        for p in source:
            if "gebyr" not in p.lower():
                continue
            v = _gebyr_i_afsnit(p)
            if v is not None:
                return v
    return None


# ---------------------------------------------------------------------------
# Afgjort af
# ---------------------------------------------------------------------------

_FORMAND = re.compile(
    r"truffet\s+af\s+formanden|formanden\s+på\s+(?:nævnets|klagenævnets)\s+vegne|formandens?\s+på\s+nævnets\s+vegne|truffet\s+af\s+(?:nævnets\s+)?formand\s+på\s+nævnets\s+vegne",
    re.IGNORECASE,
)
_NAEVNET = re.compile(
    r"truffet\s+af\s+nævnets\s+(?:formand|næstformand)|truffet\s+af\s+(?:nævnet|nævnsmedlemmer)|truffet\s+i\s+nævnsmøde|"
    r"(?:nævnet\s+)?har\s+truffet\s+afgørelse\b[^.]{0,60}?\bi\s+møde|afgørelsen\s+er\s+truffet\s+af\s+(?:formanden|næstformanden|nævnets)[^.]{0,120}?\bmedlemmer|"
    r"og\s+\d+\s+(?:andre\s+)?(?:nævns)?medlemmer|følgende\s+(?:nævns)?medlemmer|medlemmer\s+af\s+nævnet\s+har\s+deltaget|i\s+et\s+nævnsmøde|i\s+nævnsmødet|nævnet\s+har\s+i\s+møde",
    re.IGNORECASE,
)


def extract_afgjort_af(doc: ParsedDoc) -> Literal["formanden", "naevnet"] | None:
    paras = [a.tekst for a in doc.afsnit if a.type != "h"]
    ordered = list(doc.indledning[:12]) + paras[:60] + paras[-12:]
    for p in ordered:
        if _NAEVNET.search(p):
            return "naevnet"
        if _FORMAND.search(p):
            return "formanden"
    return None
