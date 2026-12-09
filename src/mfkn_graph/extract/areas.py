"""Naturområder/vandområder og kommuner (DESIGN.md §6.6)."""
from __future__ import annotations

import re
from collections import Counter

from ..models import OmraadeRef, PaaklagetRef
from ..parse import ParsedDoc
from . import vocab
from .authority import resolve_kommune

_UDEN_NR_ENHED = re.compile(r"\s*(?:m\b|km\b|ha\b|%|procent|meter|dB|mg|kg|tons?\b|stk|år\b|-\d{4}|\.\d)", re.IGNORECASE)
_NAVN_CONNECT = (
    "og", "mellem", "ved", "i", "af", "for", "samt", "åbne", "lukkede", "del", "delen", "havet", "kysten", "kyst", "hav",
    "syd", "nord", "øst", "vest", "sydlige", "nordlige", "østlige", "vestlige", "omkring", "på", "til", "sø", "søer",
    "skov", "skove", "ådal", "ådalen", "indre", "ydre", "fjord", "bugt", "vig", "odde", "enge", "mose", "heder", "hede",
)
_CAP = r"[A-ZÆØÅ][^\s,.;:()\[\]]*"
_NAVN_RX = re.compile(
    rf"\s*[,:]?\s*(?P<navn>{_CAP}(?:(?:\s+|,\s+)(?:{_CAP}|{'|'.join(_NAVN_CONNECT)})(?![\wæøåÆØÅ-]))*)"
)
_NAVN_PAREN = re.compile(r"\s*\((?P<navn>[A-ZÆØÅ][^()\[\]]{2,100}?)\)")

# type → (header-regex, nummerpræfiks)
_TYPER: tuple[tuple[str, re.Pattern[str], str], ...] = (
    ("natura2000", re.compile(r"Natura[\s-]*2000[-\s]*(?:områd(?:e|et|er|erne|ets|ernes)?|lokalitet(?:er|erne|en)?)\b[-\s]*(?:nr\.?\s*)?", re.IGNORECASE), ""),
    ("habitatomraade", re.compile(r"(?:EF-?\s*)?habitat[-\s]*områd(?:e|et|er|erne|ets|ernes)?\b[-\s]*(?:nr\.?\s*)?", re.IGNORECASE), "H"),
    ("fuglebeskyttelsesomraade", re.compile(r"(?:EF-?\s*)?fuglebeskyttelses[-\s]*områd(?:e|et|er|erne|ets|ernes)?\b[-\s]*(?:nr\.?\s*)?", re.IGNORECASE), "F"),
    ("ramsar", re.compile(r"Ramsar[-\s]*(?:områd(?:e|et|er|erne|ets|ernes)?|lokalitet(?:er|erne)?)\b[-\s]*(?:nr\.?\s*)?", re.IGNORECASE), "R?"),
    ("vandomraade", re.compile(r"\bvandområd(?:e|et|er|erne|ets|ernes)(?![\wæøå])[-\s]*(?:nr\.?\s*)?", re.IGNORECASE), ""),
)

_SEP = re.compile(r"\s*(?:,|\boch\b|\bog\b|\bsamt\b|\+|/|\beller\b)\s*(?:nr\.?\s*)?", re.IGNORECASE)


def _num_token(prefix: str):
    # habitat/fugle: nummer med valgfrit bogstav-præfiks ("H143" eller "143"); ramsar: valgfrit "R"; andre: kun tal
    if prefix == "R?":
        return re.compile(r"(?:R\s?)?(?P<n>\d{1,3})(?!\d)")
    letter = re.escape(prefix) if prefix else ""
    if prefix:
        return re.compile(rf"(?:{letter}\s?)?(?P<n>\d{{1,3}})(?!\d)", re.IGNORECASE)
    return re.compile(r"(?P<n>\d{1,3})(?![\d])")


def _parse_numbers(text: str, pos: int, prefix: str) -> tuple[list[str], int]:
    tok = _num_token(prefix)
    nums: list[str] = []
    m = tok.match(text, pos)
    end = pos
    while m:
        if _UDEN_NR_ENHED.match(text, m.end()) and (not nums or True):
            if nums:
                break
            # første tal efterfulgt af enhed → ikke et områdenummer
            return [], pos
        # undgå "vandområde 2 i" osv.: tal skal følges af mellemrum/skilletegn/slut
        nums.append(m.group("n"))
        end = m.end()
        sep = _SEP.match(text, end)
        if not sep:
            break
        nxt = tok.match(text, sep.end())
        if not nxt:
            break
        # kræv bogstavpræfiks ved senere tal hvis første havde det og tallet ellers er tvetydigt
        m = nxt
    return nums, end


def _uddrag(text: str, s: int, e: int) -> str:
    a = max(text.rfind(". ", 0, s) + 2, s - 150, 0)
    b = e + 150
    nxt = text.find(". ", e, b)
    if nxt != -1:
        b = nxt + 1
    return re.sub(r"\s+", " ", text[a:b]).strip()[:300]


_STOP_TOKEN = re.compile(
    r"^(?:EF-?)?(?:fuglebeskyttelses\w*|habitat\w*|ramsar\w*|natura|H\d+|F\d+|R\d+|nr\.?|det|den|der|naturstyrelsen|miljøstyrelsen|"
    r"kommune\w*|styrelsen|nævnet|klager\w*|ifølge|jf)$",
    re.IGNORECASE,
)
_MAX_NR = {"natura2000": 260, "habitatomraade": 260, "fuglebeskyttelsesomraade": 150, "ramsar": 30, "vandomraade": 300}


def _clean_navn(navn: str) -> str | None:
    words = navn.replace(" ,", ",").split()
    for i, w in enumerate(words):
        if _STOP_TOKEN.match(w.strip(",")):
            words = words[:i]
            break
    if words and words[-1].endswith("-"):
        return None
    while words and words[-1].rstrip(",").lower() in _NAVN_CONNECT and words[-1][0].islower():
        words.pop()
    n = " ".join(words).strip(" ,")
    if len(n) < 3 or len(n) > 110:
        return None
    # navne der blot er sætningsstart / generiske ord
    if n.split()[0] in {"Ifølge", "Det", "Den", "Der", "Efter", "Se", "Miljøstyrelsen", "Styrelsen", "Nævnet", "Klager", "Klagerne", "Området", "Områderne"}:
        return None
    return n


_DEL_AF_VERB = re.compile(
    r"\b(?:består\s+af|omfatter|indeholder|udgøres\s+af|inkluderer|herunder)\b",
    re.IGNORECASE,
)
_UNDER_TYPER = {"habitatomraade", "fuglebeskyttelsesomraade", "ramsar"}


def extract_omraader(doc: ParsedDoc) -> list[OmraadeRef]:
    text = doc.tekst
    found: dict[str, dict] = {}
    order: list[str] = []
    # (start, end, typ, key) for alle forekomster til udtræk af del_af-relationer inden for samme sætning
    spans: list[tuple[int, int, str, str]] = []
    for typ, hdr, prefix in _TYPER:
        for m in hdr.finditer(text):
            nums, end = _parse_numbers(text, m.end(), prefix)
            if not nums:
                continue
            navn = None
            if len(nums) == 1:
                nm = _NAVN_RX.match(text, end) or _NAVN_PAREN.match(text, end)
                if nm:
                    navn = _clean_navn(nm.group("navn"))
            uddrag = _uddrag(text, m.start(), end)
            for n in nums:
                lead = prefix if prefix in ("H", "F") else ""
                if int(n) > _MAX_NR[typ] or int(n) == 0:
                    continue
                nr = f"{lead}{n}"
                key = f"{typ}:{nr}"
                spans.append((m.start(), end, typ, key))
                d = found.get(key)
                if d is None:
                    d = {"typ": typ, "nr": nr, "navne": Counter(), "uddrag": uddrag, "del_af": []}
                    found[key] = d
                    order.append(key)
                if navn:
                    d["navne"][navn] += 1

    # Kobl H-/F-/Ramsar-delområder til overordnet Natura 2000-område i samme sætning
    # fx "Natura 2000-område nr. 162, ..., består af habitatområde H143 og fuglebeskyttelsesområde F95 og F96."
    spans.sort()
    for i, (_s, end, typ, parent_key) in enumerate(spans):
        if typ != "natura2000":
            continue
        # Hvis flere Natura 2000-numre står i samme opremsning (samme m.start/end), er tilknytningen tvetydig
        if sum(1 for s2, e2, t2, _ in spans if t2 == "natura2000" and s2 == _s and e2 == end) > 1:
            continue
        sent_end = text.find(". ", end)
        if sent_end == -1:
            sent_end = len(text)
        # Stop også hvis et nyt Natura 2000-område nævnes i samme sætning
        nxt_n2k = next((s2 for s2, _e2, t2, _k2 in spans[i + 1:] if t2 == "natura2000" and s2 < sent_end), sent_end)
        window_end = min(sent_end, nxt_n2k, end + 350)
        seg = text[end:window_end]
        vm = _DEL_AF_VERB.search(seg)
        if not vm:
            continue
        verb_pos = end + vm.end()
        for s2, _e2, t2, child_key in spans:
            if t2 in _UNDER_TYPER and verb_pos <= s2 < window_end:
                if parent_key not in found[child_key]["del_af"]:
                    found[child_key]["del_af"].append(parent_key)

    out: list[OmraadeRef] = []
    for key in order:
        d = found[key]
        navn = None
        if d["navne"]:
            # hyppigste; ved lighed det længste
            navn = sorted(d["navne"].items(), key=lambda kv: (-kv[1], -len(kv[0])))[0][0]
        out.append(OmraadeRef(key=key, type=d["typ"], nr=d["nr"], navn=navn, uddrag=d["uddrag"], del_af=d["del_af"]))
    return out


# ---------------------------------------------------------------------------
# Kommuner
# ---------------------------------------------------------------------------

_I_KOMMUNE = re.compile(
    r"\b(?:i|for|af|på|ved|til|fra)\s+(?P<n>[A-ZÆØÅ][\wæøåÆØÅ\-]*(?:\s+[A-ZÆØÅ][\wæøåÆØÅ\-]*)?)\s+(?:[Kk]ommune[sr]?|[Rr]egionskommune)\b"
)
_I_KOMMUNER = re.compile(r"\b(?:i|for)\s+(?P<n>[A-ZÆØÅ][^.;:()]{2,80}?)\s+[Kk]ommuner\b")
_ALLE_KOMMUNE = re.compile(
    r"(?<![\wæøå-])(?P<n>[A-ZÆØÅ][\wæøåÆØÅ\-]*(?:\s+[A-ZÆØÅ][\wæøåÆØÅ\-]*)?)\s+(?:[Kk]ommune[sr]?|[Rr]egionskommune)\b"
)


def _candidates(rx: re.Pattern[str], text: str) -> list[str]:
    found: list[str] = []
    for m in rx.finditer(text):
        raw = m.group("n")
        for cand in (raw, raw.split(" ", 1)[-1] if " " in raw else None):
            if cand:
                k = resolve_kommune(cand)
                if k:
                    found.append(k)
                    break
    return found


def extract_kommuner(doc: ParsedDoc, titel: str, paaklagede: list[PaaklagetRef]) -> list[str]:
    """Kommunenavne (uden 'Kommune') fra påklagede kommune-myndigheder + 'i X Kommune' i titel/indledning."""
    out: list[str] = []

    def add(k: str | None) -> None:
        if k and k not in out:
            out.append(k)

    for p in paaklagede:
        if p.myndighed.type == "kommune":
            low = p.myndighed.navn
            by = re.sub(r"\s*(?:Regionskommune|Kommune)$", "", low).strip()
            add(resolve_kommune(by))
    texts = [titel or ""] + doc.indledning[:6]
    for t in texts:
        for k in _candidates(_I_KOMMUNE, t):
            add(k)
        for m in _I_KOMMUNER.finditer(t):
            for part in re.split(r"\s*(?:,|\bog\b)\s*", m.group("n")):
                add(resolve_kommune(part))
    # tidlig fallback: kommunenavne i titlen uden "i"
    if not out:
        for k in _candidates(_ALLE_KOMMUNE, titel or ""):
            add(k)
    return out
