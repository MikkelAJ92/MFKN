"""Retskilder: domme og henvisninger til andre nævnsafgørelser (DESIGN §4.2 CITERER_DOM / CITERER_AFGOERELSE).

    extract_refs(doc, egne_jnr) -> (domme, afgoerelsesreferencer)

Både brødtekst og fodnoter scannes (afsnit for afsnit, så kontekstvinduer ikke krydser afsnitsgrænser).
"""
from __future__ import annotations

import re

from ..models import AfgoerelseRef, DomRef
from ..parse import ParsedDoc
from .law_vocab import MAANED_RE, parse_dato

__all__ = ["extract_refs"]

_HYPHENS = str.maketrans({"‑": "-", "‐": "-", "‒": "-", "–": "-", "−": "-", " ": " "})
_L = r"[\wæøåÆØÅ]"
_DATO = rf"(?P<d>\d{{1,2}})\.?\s+(?P<m>{MAANED_RE})\s+(?P<y>\d{{4}})"


def _uddrag(text: str, start: int, end: int, n: int = 300) -> str:
    if len(text) <= n:
        return text.strip()
    s = max(0, start - (n - (end - start)) // 2)
    e = min(len(text), s + n)
    s = max(0, e - n)
    if s > 0:
        sp = text.find(" ", s)
        if 0 <= sp < start:
            s = sp + 1
    if e < len(text):
        sp = text.rfind(" ", end, e)
        if sp > end:
            e = sp
    return text[s:e].strip()


def _dato(m: re.Match) -> str | None:
    return parse_dato(m.group("d"), m.group("m"), m.group("y"))


# ---------------------------------------------------------------------------
# Domme
# ---------------------------------------------------------------------------

_EU_SAG = re.compile(r"(?<![\w-])([CT])-(\d{1,4})/(\d{2,4})(?!\d)")
_EU_SAG_LIST = re.compile(r"\s*(?:,|og|samt|til)\s+([CT])-(\d{1,4})/(\d{2,4})(?!\d)")
_EU_DOM_DATO = re.compile(
    rf"(?:dom|kendelse|afgørelse|præjudiciel\w*)\s+(?:af|fra)\s+{_DATO}", re.I
)
_PRAEMIS = re.compile(
    r"^\s*,?\s*(?:[^,.;()]{0,80}?,\s*)?(?:præmis(?:serne)?|pr\.|præm\.)\s*(\d+(?:\s*(?:-|,|og|samt)\s*\d+)*)", re.I
)
_NAVN = re.compile(r"^\s*,\s*([A-ZÆØÅ][^,.;()\[\]:/]{0,70}?)(?=\s*(?:,|\.|;|\)|$))")
_NAVN_IKKE = re.compile(r"^(?:præmis|pr\.|punkt|jf|se|at|som|hvor|hvorefter|og)\b", re.I)

_UFR = re.compile(
    r"(?<![\wæøåÆØÅ])(?:UfR|U)[. ]?\s?(\d{4})\s?\.\s?(\d{1,4})(/\d)?\s?([HØV])(?![\wæøåÆØÅ])"
)
_UFR_DOMSTOL = {"H": "Højesteret", "Ø": "Østre Landsret", "V": "Vestre Landsret"}

_DK_DOM = re.compile(
    rf"(?P<court>Højesterets|Østre\s+Landsrets|Vestre\s+Landsrets|Sø-\s+og\s+Handelsrettens|"
    rf"Landsrettens|Byrettens|Retten\s+i\s+{_L}+s?|Højesteret|Østre\s+Landsret|Vestre\s+Landsret)"
    rf"\s+(?:dom|kendelse|kære(?:n)?kendelse)\s+(?:af|fra)\s+{_DATO}"
    rf"(?P<rest>.{{0,160}})",
    re.S,
)
_DK_SAGSNR = re.compile(
    r"(?:\bi\s+)?(?:sag(?:en)?\s*(?:nr\.?)?\s*|\(\s*)"
    r"(?P<nr>BS[- ]?[\w/-]*\d[\w/-]*|[A-ZÆØÅ]{1,2}-\d+-\d+|\d{1,5}/\d{4}(?:-[A-ZÆØÅ]+)?)"
)


def _domstol_dk(court: str) -> str:
    c = re.sub(r"\s+", " ", court.lower())
    if c.startswith("højesteret"):
        return "Højesteret"
    if c.startswith("østre"):
        return "Østre Landsret"
    if c.startswith("vestre"):
        return "Vestre Landsret"
    if c.startswith("byretten") or c.startswith("retten i"):
        return "byret"
    return "ukendt"


def _norm_praemis(p: str) -> str:
    return re.sub(r"\s+", " ", p.strip())


def norm_eu_sagsnr(ty: str, nr: str, yr: str) -> str:
    """Normalisér EU-sagsnr.: 'C', '0461', '2013' -> 'C-461/13'."""
    yr2 = yr[-2:] if len(yr) == 4 and yr.startswith(("19", "20")) else yr
    return f"{ty.upper()}-{int(nr)}/{yr2}"


def _domme_i(text: str, out: dict[str, DomRef]) -> None:
    def add(ref: DomRef) -> None:
        old = out.get(ref.key)
        if old is None:
            out[ref.key] = ref
            return
        if ref.praemis and (not old.praemis or ref.praemis not in old.praemis.split("; ")):
            old.praemis = f"{old.praemis}; {ref.praemis}" if old.praemis else ref.praemis
        old.dato = old.dato or ref.dato
        old.navn = old.navn or ref.navn
        old.sagsnr = old.sagsnr or ref.sagsnr

    # EU-domme: C-xxx/yy (eller C-xxx/yyyy)
    pos = 0
    for m in _EU_SAG.finditer(text):
        if m.start() < pos:
            continue
        sager = [(m.group(1), m.group(2), m.group(3))]
        end = m.end()
        while True:
            lm = _EU_SAG_LIST.match(text, end)
            if not lm:
                break
            sager.append((lm.group(1), lm.group(2), lm.group(3)))
            end = lm.end()
        pos = end
        before = text[max(0, m.start() - 180):m.start()]
        dato = None
        for dm in _EU_DOM_DATO.finditer(before):
            dato = _dato(dm)
        after = text[end:end + 200]
        navn = None
        nm = _NAVN.match(after)
        if nm:
            cand = nm.group(1).strip()
            if not _NAVN_IKKE.match(cand) and not re.search(r"\d{3,}", cand):
                navn = cand
        pm = _PRAEMIS.match(after)
        praemis = _norm_praemis(pm.group(1)) if pm else None
        for ty, nr, yr in sager:
            sagsnr = norm_eu_sagsnr(ty, nr, yr)
            add(DomRef(key=f"EU:{sagsnr}", domstol="EU-Domstolen", sagsnr=sagsnr, dato=dato, navn=navn,
                       ufr=None, praemis=praemis, uddrag=_uddrag(text, m.start(), end)))

    # Ugeskrift for Retsvæsen
    for m in _UFR.finditer(text):
        suffix = m.group(4)
        ufr = f"U.{m.group(1)}.{m.group(2)}{m.group(3) or ''}{suffix}"
        add(DomRef(key=f"UFR:{ufr}", domstol=_UFR_DOMSTOL[suffix], sagsnr=None, dato=None, navn=None,
                   ufr=ufr, praemis=None, uddrag=_uddrag(text, m.start(), m.end())))

    # Danske domme: "Højesterets dom af 12. maj 2020 i sag BS-…"
    for m in _DK_DOM.finditer(text):
        domstol = _domstol_dk(m.group("court"))
        dato = _dato(m)
        sm = _DK_SAGSNR.search(m.group("rest"))
        sagsnr = re.sub(r"\s+", "", sm.group("nr")) if sm else None
        key = f"DK:{domstol}:{dato}" + (f":{sagsnr}" if sagsnr else "")
        add(DomRef(key=key, domstol=domstol, sagsnr=sagsnr, dato=dato, navn=None, ufr=None, praemis=None,
                   uddrag=_uddrag(text, m.start(), m.end())))


# ---------------------------------------------------------------------------
# Afgørelsesreferencer
# ---------------------------------------------------------------------------

_JNR_MFKN = re.compile(r"(?<![\d/.-])(\d{2}/\d{5})(?![\d/])")
_JNR_NMK = re.compile(r"(?<![\w-])((?:NMK|MKN|NKN|MFK|FKN)-\d{1,3}-\d{3,6})(?![\w-])")
_JNR_GAMMEL = re.compile(r"(?<![\d/-])(\d{2}-\d{2}/\d{3}-\d{3,4})(?![\d/])")
_MAD = re.compile(r"(?<![\wæøåÆØÅ])MAD\s?(\d{4})\.(\d{1,4})(?![\d])")
_KONTEKST = re.compile(
    r"afgørelse|\bsag(?:s?nr|s?nummer|en|er|erne|s)?\b|j\.?\s?nr|journal|klagenævn|nævnets?\b|kendelse|orientering", re.I
)
_NAEVN = re.compile(
    r"(?P<n>Natur-\s+og\s+Miljøklagenævnet|Miljø-\s+og\s+Fødevareklagenævnet|Naturklagenævnet|Miljøklagenævnet|"
    r"Planklagenævnet|Fødevareklagenævnet)(?:s)?\s+"
    r"(?:(?:ældre|tidligere|nye|seneste)\s+)?(?:afgørelse|kendelse)(?:r)?\s+(?:af|fra)\s+" + _DATO
    + r"(?P<rest>.{0,120})",
    re.S,
)
_NAEVN_UDSTEDER = [
    (re.compile(r"Natur-\s+og\s+Miljøklagenævnet", re.I), "NMKN"),
    (re.compile(r"Miljø-\s+og\s+Fødevareklagenævnet", re.I), "MFKN"),
    (re.compile(r"Naturklagenævnet", re.I), "NKN"),
    (re.compile(r"(?<!og )Miljøklagenævnet", re.I), "MKN"),
]
_REST_JNR = re.compile(
    r"^\s*(?:\(|,|i\s+sag(?:en)?(?:\s*nr\.?)?|i\s+sagsnummer|j\.?\s?nr\.?|sagsnr\.?|sagsnummer)?\s*:?\s*"
    r"(?:j\.?\s?nr\.?\s*|sagsnr\.?\s*|nr\.?\s*)?"
    r"(\d{2}/\d{5}|(?:NMK|MKN|NKN|MFK|FKN)-\d{1,3}-\d{3,6}|\d{2}-\d{2}/\d{3}-\d{3,4})",
    re.I,
)


def _udsteder_fra_kontekst(before: str, jnr: str | None) -> str | None:
    if jnr and (jnr.startswith(("NMK-", "MKN-", "NKN-")) or re.fullmatch(r"\d{2}-\d{2}/\d{3}-\d{3,4}", jnr)):
        return _udsteder_fra_jnr(jnr)
    best: tuple[int, str] | None = None
    for rx, name in _NAEVN_UDSTEDER:
        for m in rx.finditer(before):
            if best is None or m.start() > best[0]:
                best = (m.start(), name)
    if best:
        return best[1]
    return _udsteder_fra_jnr(jnr)


def _udsteder_fra_jnr(jnr: str | None) -> str | None:
    if not jnr:
        return None
    if jnr.startswith("NMK-"):
        return "NMKN"
    if jnr.startswith("MKN-"):
        return "MKN"
    if jnr.startswith("NKN-"):
        return "NKN"
    if re.fullmatch(r"\d{2}-\d{2}/\d{3}-\d{3,4}", jnr):
        return "NKN"
    if re.fullmatch(r"\d{2}/\d{5}", jnr):
        yy = int(jnr[:2])
        return "MFKN" if 16 <= yy <= 40 else None
    return None


def _afg_i(text: str, egne: set[str], out: dict[str, AfgoerelseRef]) -> None:
    def add(ref: AfgoerelseRef) -> None:
        old = out.get(ref.key)
        if old is None:
            out[ref.key] = ref
        else:
            old.dato = old.dato or ref.dato
            old.udsteder = old.udsteder or ref.udsteder

    covered: list[tuple[int, int]] = []

    def overlaps(s: int, e: int) -> bool:
        return any(s < ce and e > cs for cs, ce in covered)

    # 1) "<nævn>s afgørelse af <dato> [(jnr)]"
    for m in _NAEVN.finditer(text):
        dato = _dato(m)
        udsteder = next((n for rx, n in _NAEVN_UDSTEDER if rx.match(m.group("n"))), None)
        rest = m.group("rest")
        jm = _REST_JNR.match(rest)
        jnr = jm.group(1) if jm else None
        end = m.end("y") + (jm.end() if jm else 0)
        if jnr and jnr in egne:
            covered.append((m.start(), end))
            continue
        covered.append((m.start(), end))
        if jnr:
            add(AfgoerelseRef(key=f"jnr:{jnr}", jnr=jnr, dato=dato, udsteder=udsteder,
                              raw=text[m.start():end].strip(), uddrag=_uddrag(text, m.start(), end)))
        else:
            add(AfgoerelseRef(key=f"ref:{udsteder or 'ukendt'}:{dato}", jnr=None, dato=dato, udsteder=udsteder,
                              raw=text[m.start():end].strip(), uddrag=_uddrag(text, m.start(), end)))

    # 2) rene jnr-mønstre (kræver afgørelses-/sagskontekst for YY/NNNNN)
    for rx, kraev_kontekst in ((_JNR_NMK, False), (_JNR_GAMMEL, False), (_JNR_MFKN, True)):
        for m in rx.finditer(text):
            jnr = m.group(1)
            if jnr in egne:
                continue
            if overlaps(m.start(), m.end()):
                # dækket af en "nævnets afgørelse af dato (jnr)"-henvisning; jnr-kanten er allerede oprettet
                continue
            if kraev_kontekst:
                vindue = text[max(0, m.start() - 80):m.end() + 30]
                if not _KONTEKST.search(vindue):
                    continue
            before = text[max(0, m.start() - 120):m.start()]
            add(AfgoerelseRef(key=f"jnr:{jnr}", jnr=jnr, dato=None, udsteder=_udsteder_fra_kontekst(before, jnr),
                              raw=jnr, uddrag=_uddrag(text, m.start(), m.end())))

    # 3) MAD-henvisninger
    for m in _MAD.finditer(text):
        ref = f"MAD {m.group(1)}.{m.group(2)}"
        add(AfgoerelseRef(key=f"ref:MAD:{m.group(1)}.{m.group(2)}", jnr=None, dato=None, udsteder=None,
                          raw=ref, uddrag=_uddrag(text, m.start(), m.end())))


# ---------------------------------------------------------------------------
# Hovedfunktion
# ---------------------------------------------------------------------------

def extract_refs(doc: ParsedDoc, egne_jnr: list[str]) -> tuple[list[DomRef], list[AfgoerelseRef]]:
    egne = {j.strip() for j in (egne_jnr or []) if j}
    segmenter = [a.tekst for a in doc.afsnit] + [t for _n, t in sorted(doc.fodnoter.items())]
    domme: dict[str, DomRef] = {}
    afg: dict[str, AfgoerelseRef] = {}
    for seg in segmenter:
        t = re.sub(r"\s*\[\d{1,3}\]", " ", seg.translate(_HYPHENS))
        t = re.sub(r"[ ]{2,}", " ", t)
        _domme_i(t, domme)
        _afg_i(t, egne, afg)
    # ref med nøgle ref:… hvis samme afgørelse også optræder med jnr (ens dato) beholdes begge; load-trinnet løser
    return list(domme.values()), list(afg.values())
