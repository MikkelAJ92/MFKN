"""Verifikation i kode (ikke i modellen): citater skal findes ordret i kildeteksten; bestemmelser normaliseres til
`Bestemmelse.key`; henvisninger (jnr/domme) udtrækkes så de kan kobles i grafen."""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from typing import Any, Iterable

from ..models import bestemmelse_key

CITAT_MAX_TEGN = 500
MIN_DEL_MED_UDELADELSE = 8  # hver del af et citat med "…" skal være mindst så lang (ellers matcher alt)
MAX_UDELADELSE_SPAEND = 2000  # maks. tegnspænd fra start af første del til slut af sidste del ved "…"

_QUOTES = dict.fromkeys(map(ord, "“”„‟«»″\""), '"')
_QUOTES.update(dict.fromkeys(map(ord, "‘’‚‛′`´"), "'"))
_DASHES = dict.fromkeys(map(ord, "‐‑‒–—―−"), "-")
_INVISIBLE = dict.fromkeys(map(ord, "­​‌‍⁠﻿"), None)
_FN = re.compile(r"\[\d{1,3}\]")
_ELLIPSIS = re.compile(r"\[\s*(?:…|\.{3})\s*\]|…|\.{3,}")


def normaliser(s: str) -> str:
    """Normalisér til sammenligning: blød bindestreg/usynlige tegn væk, typografiske anførselstegn og tankestreger
    til ASCII, fodnotemarkører [n] væk, whitespace samlet, små bogstaver. (Ikke ordret på store/små bogstaver:
    modellen retter ofte første bogstav.)"""
    s = unicodedata.normalize("NFC", s or "")
    s = s.translate(_INVISIBLE).translate(_QUOTES).translate(_DASHES).replace(" ", " ")
    s = _FN.sub("", s)
    s = re.sub(r"\s+", " ", s).strip().casefold()
    return s


@dataclass
class CitatResultat:
    verificeret: bool
    metode: str | None  # 'ordret' | 'med_udeladelser' | None
    aarsag: str | None = None  # hvis ikke verificeret
    for_langt: bool = False


def verificer_citat(citat: str, kilde: str, max_spaend: int = MAX_UDELADELSE_SPAEND) -> CitatResultat:
    """Findes `citat` ordret i `kilde`? Delene omkring "…" skal findes i rækkefølge og inden for `max_spaend` tegn."""
    for_langt = len(citat or "") > CITAT_MAX_TEGN
    if not citat or not citat.strip():
        return CitatResultat(False, None, "tomt citat", for_langt)
    nk = normaliser(kilde)
    nc = normaliser(citat)
    if not nc:
        return CitatResultat(False, None, "tomt citat", for_langt)
    dele = [normaliser(p).strip(" .,;:") for p in _ELLIPSIS.split(citat)]
    dele = [p for p in dele if p]
    if len(dele) <= 1 and not _ELLIPSIS.search(citat):
        return CitatResultat(nc in nk, "ordret" if nc in nk else None, None if nc in nk else "findes ikke i teksten",
                             for_langt)
    if not dele:
        return CitatResultat(False, None, "kun udeladelsestegn", for_langt)
    if len(dele) == 1:  # citat med ledende/afsluttende "…"
        ok = dele[0] in nk
        return CitatResultat(ok, "med_udeladelser" if ok else None, None if ok else "findes ikke i teksten", for_langt)
    for p in dele:
        if len(p) < MIN_DEL_MED_UDELADELSE:
            return CitatResultat(False, None, "del af citat mellem udeladelser er for kort til at verificere", for_langt)
    # Prøv fra hver forekomst af første del, så gentagne fraser tidligere i teksten ikke giver falsk negativ,
    # men kræv at hele citatet samlet ligger inden for max_spaend tegn.
    fundet_i_raekkefoelge = False
    start = 0
    while True:
        first = nk.find(dele[0], start)
        if first < 0:
            break
        pos = first + len(dele[0])
        ok = True
        for p in dele[1:]:
            i = nk.find(p, pos)
            if i < 0:
                ok = False
                break
            pos = i + len(p)
        if ok:
            fundet_i_raekkefoelge = True
            if pos - first <= max_spaend:
                return CitatResultat(True, "med_udeladelser", None, for_langt)
        start = first + 1
    if fundet_i_raekkefoelge:
        return CitatResultat(False, None, f"delene i citatet ligger mere end {max_spaend} tegn fra hinanden", for_langt)
    return CitatResultat(False, None, "del af citatet findes ikke i teksten (i rækkefølge)", for_langt)


# --------------------------------------------------------------------------- bestemmelser

def normaliser_bestemmelse(tekst: str) -> list[dict[str, Any]]:
    """'mbl § 24 a, stk. 2' -> [{raw, retsakt_key, paragraf, key}]. Ukendt lov/paragraf -> key=None.

    Bruger samme parsing som MCP-værktøjerne (`extract.laws.normalize_retsakt` + aliaser)."""
    from ..tools.queries import parse_bestemmelse

    p = parse_bestemmelse(tekst)
    rk, paras = p["retsakt_key"], p["paragraffer"]
    if not rk or not paras:
        return [{"raw": tekst, "retsakt_key": rk, "paragraf": paras[0] if paras else None, "key": None}]
    return [{"raw": tekst, "retsakt_key": rk, "paragraf": x, "key": bestemmelse_key(rk, x)} for x in paras]


def normaliser_bestemmelser(tekster: Iterable[str]) -> list[dict[str, Any]]:
    out, seen = [], set()
    for t in tekster:
        for r in normaliser_bestemmelse(t):
            k = r["key"] or ("raw:" + r["raw"])
            if k not in seen:
                seen.add(k)
                out.append(r)
    return out


def keys_i_graf(keys: list[str]) -> set[str]:
    """Hvilke Bestemmelse.key findes i grafen (read-only). Tom mængde hvis der ikke er nogen at slå op."""
    if not keys:
        return set()
    from ..tools import db

    return {r["key"] for r in db.read("MATCH (b:Bestemmelse) WHERE b.key IN $keys RETURN b.key AS key", keys=keys)}


def berig_bestemmelser(tekster: Iterable[str], graf: bool = True) -> list[dict[str, Any]]:
    """normaliser_bestemmelser + `i_graf: bool|None` (None hvis grafen ikke blev spurgt)."""
    rs = normaliser_bestemmelser(tekster)
    fundet = keys_i_graf([r["key"] for r in rs if r["key"]]) if graf else None
    for r in rs:
        r["i_graf"] = None if fundet is None else bool(r["key"] and r["key"] in fundet)
    return rs


# --------------------------------------------------------------------------- henvisninger

_JNR = re.compile(r"\b(\d{2}/\d{3,6}|[A-ZÆØÅ]{2,5}-\d{1,3}-\d{3,6})\b")
_DOM = re.compile(r"\b([CT])\s*[-–]?\s*(\d{1,4})\s*/\s*(\d{2,4})\b", re.I)
_UFR = re.compile(r"(?<![\wæøåÆØÅ])(?:UfR|U)[. ]?\s?(\d{4})\s?\.\s?(\d{1,4})(/\d)?\s?([HØV])(?![\wæøåÆØÅ])")


def parse_henvisninger(tekster: Iterable[str]) -> dict[str, list[str]]:
    """-> {'jnr': ['23/04985'], 'domme': ['EU:C-461/13', 'UFR:U.2015.123H']} (kun det der kan genkendes)."""
    from ..extract.refs import norm_eu_sagsnr

    jnr: list[str] = []
    domme: list[str] = []
    for t in tekster:
        for m in _DOM.finditer(t):
            k = f"EU:{norm_eu_sagsnr(m.group(1), m.group(2), m.group(3))}"
            if k not in domme:
                domme.append(k)
        for m in _UFR.finditer(t):
            k = f"UFR:U.{m.group(1)}.{m.group(2)}{m.group(3) or ''}{m.group(4)}"
            if k not in domme:
                domme.append(k)
        rest = _UFR.sub(" ", _DOM.sub(" ", t))
        for m in _JNR.finditer(rest):
            if m.group(1) not in jnr:
                jnr.append(m.group(1))
    return {"jnr": jnr, "domme": domme}
