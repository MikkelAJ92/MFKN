"""Emne-klassifikation (keyword-regler fra vocab.EMNER, DESIGN.md §4.4)."""
from __future__ import annotations

import re

from ..models import EmneRef
from ..parse import ParsedDoc
from . import vocab

_COMPILED = vocab.compile_emner()
MAX_EMNER = 4
# Standardafsnit (skabelontekst) der ikke siger noget om sagens emne
_BOILERPLATE = (
    "har truffet afgørelse efter", "klagegebyr", "er endelig og kan ikke indbringes", "truffet af formanden",
    "retssag til prøvelse", "indbringes for anden administrativ myndighed", "gebyrbekendtgørelse",
)
_TITEL_PREFIX = (
    "ophævelse og hjemvisning", "ikke medhold", "afvisning", "stadfæstelse", "afslag på opsættende virkning",
    "afslag på ophævelse af opsættende virkning", "afslag på anmodning om", "afgørelse i sag om", "afgørelse",
    "klage over afgørelse om", "klage over",
)


_PREFIX_RX = re.compile(
    r"^(?:ophævelse\s+og\s+hjemvisning|ikke\s+medhold|delvist\s+medhold|medhold|afvisning|stadfæstelse(?:\s+med\s+ændring)?|hjemvisning|ophævelse|"
    r"afslag\s+på\s+(?:anmodning\s+om\s+)?(?:genoptagelse|(?:ophævelse\s+af\s+)?opsættende\s+virkning)|opsættende\s+virkning)"
    r"(?:\s+(?:af\s+klage|i\s+klage\s+over|af\s+klage\s+over|i\s+sag\s+om|af|vedrørende|over))?\s*",
    re.IGNORECASE,
)


def _count(text: str, patterns) -> int:
    n = 0
    for rx in patterns:
        n += len(rx.findall(text))
    return n


def _titel_tekst(titel: str) -> str:
    t = titel or ""
    # fjern gamle "Nr 130, juni 1997 - NATURKLAGENÆVNET ORIENTERER"-titler
    if "ORIENTERER" in t.upper():
        return ""
    out = []
    for line in t.split("\n"):
        out.append(_PREFIX_RX.sub("", line.strip()))
    return "\n".join(out)


def _tekst_kilde(doc: ParsedDoc) -> str:
    """Indledning (uden skabelon-sætninger) + overskrifter."""
    parts: list[str] = []
    for p in doc.indledning:
        low = p.lower()
        if any(b in low for b in _BOILERPLATE):
            continue
        parts.append(p)
    parts.extend(a.tekst for a in doc.afsnit if a.type == "h")
    return "\n".join(parts)


def extract_emner(doc: ParsedDoc, titel: str) -> list[EmneRef]:
    """Typisk 1-4 emner. kilde='titel' ved match i titlen, ellers 'tekst' (indledning + overskrifter)."""
    titel_t = _titel_tekst(titel)
    tekst_t = _tekst_kilde(doc)
    scored: list[tuple[int, int, int, vocab.EmneDef, str]] = []  # (-kilde_titel, -score, rækkefølge, def, kilde)
    for order, (e, pats) in enumerate(_COMPILED):
        t_hits = _count(titel_t, pats) if titel_t else 0
        if t_hits:
            scored.append((0, -t_hits, order, e, "titel"))
            continue
        x_hits = _count(tekst_t, pats) if tekst_t else 0
        if x_hits:
            scored.append((1, -x_hits, order, e, "tekst"))
    if re.search(r"opsættende\s+virkning", (titel_t or "") + " " + tekst_t, re.IGNORECASE):
        scored = [x for x in scored if x[3].navn != "afslag"]
    scored.sort(key=lambda x: (x[0], x[1], x[2]))
    # Afgørelsestype-emner vægtes lidt lavere end aktivitet i "tekst"-kilden, så projekttypen kommer med
    chosen: list[tuple[vocab.EmneDef, str]] = []
    n_type = 0
    for _, _, _, e, kilde in scored:
        if len(chosen) >= MAX_EMNER:
            break
        if kilde == "tekst" and e.kategori == "afgoerelsestype":
            if n_type >= 2:
                continue
            n_type += 1
        chosen.append((e, kilde))
    return [EmneRef(navn=e.navn, kilde=k) for e, k in chosen]  # type: ignore[arg-type]
