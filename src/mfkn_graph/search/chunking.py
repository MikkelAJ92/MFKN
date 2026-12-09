"""Afgørelse (HTML) → sektionsopdelte tekststykker (`Chunk`) til semantisk søgning (TOOL_DESIGN §4).

    chunks = chunk_afgoerelse(afg_id, html)

* Sektioner afgrænses af overskrifter (h1-h6; for ældre afgørelser også "pseudo-overskrifter":
  korte, nummererede afsnit som "1. Klagen til nævnet").
* Overskriftsstien ("4. Nævnets bemærkninger > 4.2 Støj") følger overskriftsniveauerne.
* Sektionstype udledes af overskriften (`sektionstype`); undersektioner arver forælderens type.
* Lange sektioner splittes på afsnitsgrænser til ~TARGET tegn (max MAX) med ét afsnits overlap;
  meget korte afsnit/sektioner flettes. Fodnoter medtages ikke.
* Afgørelser uden overskrifter chunkes rent på længde (sektionstype "andet").
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from ..parse import parse_body

TARGET = 1500
MAX = 2000
MIN_CHUNK = 250  # kortere stykker flettes ind i nabo hvis det kan være der
OVERLAP_MAX = 500  # overlap-afsnit længere end dette bruges ikke

SEKTIONSTYPER = ("afgoerelse", "klagen", "sagens_oplysninger", "bemaerkninger", "retsgrundlag",
                 "naevnets_vurdering", "andet")

_NUM = re.compile(r"^\s*(?:\d+(?:\.\d+)*\.?|[A-Za-z]\)|[IVX]+\.)\s+")
_FN_MARK = re.compile(r"\[\d{1,3}\]")

_RE_NAEVN = re.compile(
    r"n[æe]vne?ts?\s+(øvrige\s+|supplerende\s+|indledende\s+)?"
    r"(bemærkninger|vurdering|begrundelse|prøvelse|stillingtagen|overvejelser)|"
    r"^(nævnets|klagenævnets)\s+(afgørelse|bemærkninger)|"
    r"klagenævnet\s+(bemærker|vurderer)", re.I)
_RE_AFG = re.compile(r"^((miljø.*?|natur.*?|fødevare.*?|klage)?n[æe]vne?ts?\s+)?afgørelse(n)?$", re.I)
_RE_RET = re.compile(r"retsgrundlag|regelgrundlag|lovgrundlag|retlige?\s+(grundlag|ramme|rammer|regler)|"
                     r"gældende\s+(regler|ret)|^lovgivning|^regelsættet|^reglerne$", re.I)
_RE_KLAGER_BEM = re.compile(r"^klager\w*\s+(\w+\s+)?bemærkninger|^klager\w*\s+(supplerende\s+)?(anbringender|synspunkter)", re.I)
_RE_BEM = re.compile(r"bemærkninger|høringssvar|udtalelse|anbringender|synspunkter|^partshøring$|^høring$", re.I)
_RE_KLAGEN = re.compile(r"^klage(n|r|rne|rnes|rs)?\b|klagepunkt|klagens\s+indhold|klagernes|klagers", re.I)
_RE_SAG = re.compile(
    r"sagens\s+(oplysninger|baggrund|forhistorie|indbringelse|faktiske|omstændigheder|behandling|forløb)|"
    r"^sagsfremstilling|^sagsforløb|påklagede\s+afgørelse|redegørelse\s+for\s+sagen|^nye\s+oplysninger|"
    r"^baggrund|^kommune\w*s?\s+afgørelse|^(\w+\s+)?kommunes?\s+afgørelse|^(styrelsens|myndighedens)\s+afgørelse|"
    r"^afgørelsen\s+(fra|af)|^den\s+(indbragte|omhandlede)|^sagens\s+", re.I)


_VERB = re.compile(r"\b(har|er|blev|skal|kan|vil|må|fremgår|anført|mener)\b", re.I)


def _strip_num(s: str) -> str:
    return _NUM.sub("", s).strip()


def sektionstype(overskrift: str | None) -> str:
    """Sektionstype ud fra en overskrift (kun overskriften selv; arv håndteres af kalderen)."""
    if not overskrift:
        return "andet"
    h = _strip_num(overskrift).strip(" :")
    if _RE_AFG.match(h):
        return "afgoerelse"
    if _RE_NAEVN.search(h):
        return "naevnets_vurdering"
    if _RE_RET.search(h):
        return "retsgrundlag"
    if _RE_KLAGER_BEM.search(h):
        return "klagen"
    if _RE_BEM.search(h):
        return "bemaerkninger"
    if _RE_KLAGEN.search(h):
        return "klagen"
    if _RE_SAG.search(h):
        return "sagens_oplysninger"
    return "andet"


@dataclass
class Chunk:
    id: str
    afgoerelse_id: str
    nr: int
    overskrift: str
    sektionstype: str
    tekst: str


# --------------------------------------------------------------------------- sektioner

@dataclass
class _Sec:
    path: str
    type: str
    paras: list[str]


def _is_pseudo_heading(text: str) -> tuple[bool, int]:
    """Er et almindeligt afsnit i virkeligheden en overskrift (ældre afgørelser uden h-tags)?"""
    t = text.strip()
    if not t or len(t) > 110 or t.endswith((";", ",")):
        return False, 0
    typ = sektionstype(t)
    m = re.match(r"^(\d+(?:\.\d+)*)\.?\s+[A-ZÆØÅ\[]", t)
    if m and not t.endswith(".") and (typ != "andet" or len(t) <= 45):
        return True, 2 + m.group(1).count(".")
    if len(t) <= 90 and typ != "andet" and not t.endswith(".") and not _VERB.search(t):
        return True, 2
    return False, 0


def _level(text: str, niveau: int | None) -> int:
    """Overskriftsniveau; nummerering ("4." / "4.2") har forrang over h-tagget, som er uens i praksis."""
    m = re.match(r"^(\d+(?:\.\d+)*)\.?\s", text.strip())
    if m:
        return 2 + m.group(1).count(".")
    return niveau or 2


def _sections(doc) -> tuple[list[_Sec], bool]:
    """Returnerer (sektioner, har_overskrifter)."""
    afs = doc.afsnit
    any_heading = any(a.type == "h" for a in afs)
    pseudo = False
    if not any(a.type == "h" and _level(a.tekst, a.niveau) <= 2 for a in afs):
        pseudo = sum(1 for a in afs if a.type in ("p", "li") and _is_pseudo_heading(a.tekst)[0]) >= 2
    headed = any_heading or pseudo
    secs: list[_Sec] = [_Sec("", "afgoerelse" if headed else "andet", [])]
    stack: list[tuple[int, str, str]] = []  # (niveau, tekst, type)
    seen_content = False
    for a in afs:
        is_h, lvl = a.type == "h", _level(a.tekst, a.niveau)
        if not is_h and pseudo and a.type in ("p", "li"):
            is_h, lvl = _is_pseudo_heading(a.tekst)
        if is_h:
            # forside-titel: første h1 uden kendt type, før noget indhold = dokumenttitel → indledning
            if not seen_content and a.niveau == 1 and not _NUM.match(a.tekst) and sektionstype(a.tekst) == "andet":
                secs[-1].paras.append(a.tekst)
                seen_content = True
                continue
            seen_content = True
            while stack and stack[-1][0] >= lvl:
                stack.pop()
            own = sektionstype(a.tekst)
            parent = next((t for _, _, t in reversed(stack) if t != "andet"), None)
            # egen specifik type vinder; "andet" og "afgoerelse" (fx nævnets afgørelse som underafsnit af
            # vurderingen) arver forælderens type
            typ = own if own not in ("andet", "afgoerelse") else (parent or own)
            stack.append((lvl, a.tekst, typ))
            secs.append(_Sec(" > ".join(t for _, t, _ in stack), typ, []))
        else:
            seen_content = True
            secs[-1].paras.append(a.tekst)
    return [s for s in secs if any(p.strip() for p in s.paras)], headed


# --------------------------------------------------------------------------- pakning

def _split_long(p: str, limit: int) -> list[str]:
    """Del et meget langt afsnit på sætningsgrænser."""
    if len(p) <= limit:
        return [p]
    sents = re.split(r"(?<=[.!?])\s+(?=[A-ZÆØÅ0-9§(])", p)
    out, cur = [], ""
    for s in sents:
        while len(s) > limit:  # ekstremt lang "sætning"
            cut = s.rfind(" ", 0, limit)
            cut = cut if cut > limit // 2 else limit
            if cur:
                out.append(cur)
                cur = ""
            out.append(s[:cut].strip())
            s = s[cut:].strip()
        if cur and len(cur) + 1 + len(s) > TARGET:
            out.append(cur)
            cur = s
        else:
            cur = f"{cur} {s}".strip()
    if cur:
        out.append(cur)
    return out


def _pack(paras: list[str]) -> list[str]:
    """Pak afsnit i stykker ~TARGET (max MAX) med ét afsnits overlap."""
    units: list[str] = []
    for p in paras:
        units.extend(_split_long(p, MAX))
    if not units:
        return []
    chunks: list[list[str]] = []
    cur: list[str] = []
    size = 0
    for u in units:
        add = len(u) + (2 if cur else 0)
        if cur and (size + add > MAX or (size >= TARGET)):
            chunks.append(cur)
            last = cur[-1]
            cur = [last] if len(last) <= OVERLAP_MAX and len(last) + len(u) + 2 <= MAX else []
            size = sum(len(x) for x in cur)
            add = len(u) + (2 if cur else 0)
        cur.append(u)
        size += add
    if cur and (not chunks or any(x not in chunks[-1] for x in cur) or len(cur) > 1 and cur != chunks[-1][-len(cur):]):
        # undgå en afsluttende chunk der kun er overlap-afsnittet
        if not (chunks and len(cur) == 1 and cur[0] == chunks[-1][-1]):
            chunks.append(cur)
    texts = ["\n\n".join(c) for c in chunks]
    # flet en meget kort sidste chunk ind i den forrige hvis plads
    if len(texts) >= 2 and len(texts[-1]) < MIN_CHUNK and len(texts[-2]) + len(texts[-1]) + 2 <= MAX:
        last_paras = [x for x in chunks[-1] if x not in chunks[-2]]
        texts[-2] = "\n\n".join([texts[-2]] + last_paras)
        texts.pop()
    return texts


def chunk_afgoerelse(afg_id: str, html: str) -> list[Chunk]:
    doc = parse_body(html)
    if not doc.afsnit:
        return []
    secs, headed = _sections(doc)
    # Ældre struktur: kun hvis en afsluttende overskrift "AFGØRELSE" rummer hele begrundelsen → nævnets vurdering.
    # Efterfølges "Afgørelse" af fx "Klagen" (hvor begrundelsen ligger sidst uden overskrift), må den IKKE forfremmes,
    # så praksis-analysen falder tilbage til hele teksten frem for at miste nævnets begrundelse.
    if headed and secs and not any(s.type == "naevnets_vurdering" for s in secs):
        if secs[-1].path and secs[-1].type == "afgoerelse":
            secs[-1].type = "naevnets_vurdering"

    # rå stykker pr. sektion
    raw: list[tuple[str, str, str]] = []  # (overskrift, type, tekst)
    for s in secs:
        paras = [_FN_MARK.sub("", p).strip() for p in s.paras]
        paras = [re.sub(r"\s{2,}", " ", p) for p in paras if p]
        if not paras:
            continue
        for t in _pack(paras):
            raw.append((s.path, s.type, t))

    # flet meget korte stykker ind i forrige stykke (samme type), ellers næste
    merged: list[list[str]] = []
    for path, typ, txt in raw:
        if (merged and len(txt) < MIN_CHUNK and merged[-1][1] == typ
                and len(merged[-1][2]) + len(txt) + 2 <= MAX):
            lbl = f"{path.split(' > ')[-1]}\n" if path and path != merged[-1][0] else ""
            merged[-1][2] += "\n\n" + lbl + txt
        else:
            merged.append([path, typ, txt])
    # korte stykker først i listen (uden forgænger): flet ind i næste hvis samme type
    if len(merged) >= 2 and len(merged[0][2]) < MIN_CHUNK and merged[0][1] == merged[1][1] \
            and len(merged[0][2]) + len(merged[1][2]) + 2 <= MAX:
        merged[1][2] = merged[0][2] + "\n\n" + merged[1][2]
        merged.pop(0)
    return [Chunk(f"{afg_id}#{i}", afg_id, i, p, t, x) for i, (p, t, x) in enumerate(merged)]
