"""Påklagede myndigheder: "<verbum> <Myndighed>s afgørelse af <dato> om <emne>" (DESIGN.md §6.2)."""
from __future__ import annotations

import re

from ..models import MyndighedRef, PaaklagetRef
from ..parse import ParsedDoc
from . import vocab

MAANEDER = {
    "januar": 1, "februar": 2, "marts": 3, "april": 4, "maj": 5, "juni": 6, "juli": 7, "august": 8,
    "september": 9, "oktober": 10, "november": 11, "december": 12,
    "jan": 1, "feb": 2, "mar": 3, "apr": 4, "jun": 6, "jul": 7, "aug": 8, "sep": 9, "sept": 9, "okt": 10, "nov": 11, "dec": 12,
}
_MON_RE = "|".join(sorted(MAANEDER, key=len, reverse=True))

DATO_TEKST = re.compile(
    rf"(?:den\s+)?(?P<d>\d{{1,2}})\.?\s*(?P<m>{_MON_RE})\.?(?:\s+(?P<y>\d{{4}}))?", re.IGNORECASE
)
DATO_NUM = re.compile(r"(?:den\s+)?(?P<d>\d{1,2})[./-](?P<m>\d{1,2})[./-](?P<y>\d{4}|\d{2})\b")


def parse_dato(s: str) -> str | None:
    """Dansk dato → ISO. Kræver år; 'd. måned' uden år giver None."""
    m = DATO_TEKST.search(s)
    if m and m.group("y"):
        return _iso(m.group("y"), MAANEDER[m.group("m").lower()], m.group("d"))
    m = DATO_NUM.search(s)
    if m:
        y = m.group("y")
        if len(y) == 2:
            y = ("19" if int(y) > 30 else "20") + y
        return _iso(y, int(m.group("m")), m.group("d"))
    return None


def _iso(y: str | int, m: int, d: str | int) -> str | None:
    y, m, d = int(y), int(m), int(d)
    if not (1900 <= y <= 2100 and 1 <= m <= 12 and 1 <= d <= 31):
        return None
    return f"{y:04d}-{m:02d}-{d:02d}"


# ---------------------------------------------------------------------------
# Normalisering
# ---------------------------------------------------------------------------

_KOMMUNE_LOOKUP: dict[str, str] = {k.lower(): k for k in vocab.KOMMUNER}
_KOMMUNE_LOOKUP.update(vocab.KOMMUNE_ALIAS)
_REGION_LOOKUP = {r.lower(): r for r in vocab.REGIONER}
_AMT_LOOKUP = {a.lower(): a for a in vocab.AMTER}
_TYPE_RULES = [(t, re.compile(p)) for t, p in vocab.MYNDIGHEDSTYPER]


def resolve_kommune(token: str) -> str | None:
    """Kommunenavn (evt. genitiv/aliasser, uden 'Kommune') → kanonisk navn fra vokabularet, ellers None."""
    t = re.sub(r"\s+", " ", token.strip()).lower()
    if not t:
        return None
    for cand in (t, t[:-1] if t.endswith("s") else None, t.replace(" ", "-")):
        if cand and cand in _KOMMUNE_LOOKUP:
            return _KOMMUNE_LOOKUP[cand]
    return None


def _myndighedstype(navn: str) -> str:
    low = navn.lower()
    for typ, rx in _TYPE_RULES:
        if rx.search(low):
            return typ
    return "andet"


def normalize_myndighed(navn: str) -> MyndighedRef:
    """Rens navn for genitiv/stavefejl og returnér nøgle (lowercase), pæn form og type."""
    n = re.sub(r"\s+", " ", navn.replace("\xa0", " ")).strip(" ,.;:")
    n = re.sub(r"[\d'’\x92`´]+$", "", n).strip()  # fodnotenumre/apostrof klistret på navnet
    if re.fullmatch(r"(?i)miljøstyrelses", n):
        n = "Miljøstyrelsen"
    words = n.split(" ")
    last = words[-1]
    ll = last.lower()
    gen = next((k for k in vocab.GENITIV_ORD if ll.endswith(k)), None)
    if gen:
        words[-1] = last[: len(last) - len(gen)] + vocab.GENITIV_ORD[gen]
    elif len(words) >= 2 and words[0].lower() in ("miljøstyrelsen", "miljøcenter", "miljøcentret") and ll.endswith("s") and ll not in _KOMMUNE_LOOKUP:
        words[-1] = last[:-1]  # "Miljøstyrelsen Odenses" → "Miljøstyrelsen Odense"
    elif words[0].lower() in ("styrelsen", "direktoratet") and len(words) >= 3 and ll.endswith("s"):
        words[-1] = last[:-1]  # "Styrelsen for Vand- og Naturforvaltnings"
    elif words[0].lower() == "region" and len(words) >= 2 and ll.endswith("s"):
        words[-1] = last[:-1]
    elif words[0].lower().startswith("fredningsnævn") and ll.endswith("s") and len(words) >= 2:
        # "Fredningsnævnet for Nordsjællands" / "…, østlig dels"
        words[-1] = "del" if ll == "dels" else last[:-1]
    n = " ".join(words)
    # normaliser store/små bogstaver på kommune/amt/region
    low = n.lower()
    if low.endswith("regionskommune") or re.search(r"(?:^|\s)kommune$", low):
        suffix = "regionskommune" if low.endswith("regionskommune") else "kommune"
        by = n[: -len(suffix)].strip()
        canon = resolve_kommune(by)
        if canon:
            n = vocab.KOMMUNE_OFFICIELT.get(canon, f"{canon} Kommune")
        else:
            n = (by + " " if by else "") + suffix.capitalize()
    elif low.endswith(" amt"):
        n = _AMT_LOOKUP.get(low, n[:-3] + "Amt")
    elif low in _REGION_LOOKUP:
        n = _REGION_LOOKUP[low]
    # første bogstav stort
    if n:
        n = n[0].upper() + n[1:]
    return MyndighedRef(key=n.lower(), navn=n, type=_myndighedstype(n))  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# Udtræk
# ---------------------------------------------------------------------------

_PRECEDER = (
    r"(?:ophæv(?:er|ede)|stadfæst(?:er|ede)|ændr(?:er|ede)|hjemvis(?:er|te)|genoptager|tiltræder|afvis(?:er|te)|"
    r"klage[rn]?e?\s+over|klagen\s+over|klager\s+over|påklaget\s+over|\bover|påklagede|omgør|ophævelse\s+af|stadfæstelse\s+af)"
)
_NAVN = r"[A-ZÆØÅ][^\s.;:()\[\]]*(?:\s+[^\s.;:()\[\]]+){0,7}?"
_AFG = r"(?:(?:indirekte|delvise?|samlede|senere|konkrete|nye?)\s+)?\w*(?:afgørelse|tilladelse|godkendelse|påbud|afslag|dispensation|vedtagelse|beslutning|forbud|screening|miljøvurdering|lokalplan)\w*"
PAAKLAGET_RE = re.compile(
    rf"{_PRECEDER}\s+(?:(?:daværende|tidligere|nuværende)\s+)?(?P<myn>{_NAVN})(?:\s*\((?:nu|i\s+dag)\s+(?P<nu>[^)]{{3,60}})\))?\s+{_AFG}\b(?P<rest>.*)",
    re.DOTALL,
)
# Ensartet søgning efter "<Myndighed>(s) afgørelse af <dato>" (uden preceder) til fallback
FALLBACK_RE = re.compile(
    rf"(?P<myn>[A-ZÆØÅ][^\s.;:()\[\]]*(?:\s+[^\s.;:()\[\]]+){{0,4}}?\s+(?:Kommunes?|kommunes?|Amts?|Regionskommunes?)|"
    rf"(?:Miljøstyrelsens|Naturstyrelsens|Kystdirektoratets|Landbrugsstyrelsens|Fødevarestyrelsens|Energistyrelsens|Skov- og Naturstyrelsens|"
    rf"Fredningsnævnet\s+for\s+[A-ZÆØÅ][\wæøå, ]+?s|Region\s+[A-ZÆØÅ]\w+s|Vejdirektoratets|Erhvervsstyrelsens|Sundhedsstyrelsens|Trafikstyrelsens|"
    rf"Slots- og Kulturstyrelsens|Miljøministeriets|Miljø- og Fødevareministeriets|Naturstyrelsen))\s+(?:indirekte\s+)?afgørelse\s+af\s+(?P<dato>[^,.]*?\d{{4}})"
)

_ENDE = re.compile(
    r"(?:,?\s+og\s+(?=(?:hjemviser|stadfæster|ophæver|ændrer|afviser|giver|meddeler|genoptager|tiltræder)\b)|,\s+med\s+følgende|;|\s+–\s|:\s*$|\.\s+[A-ZÆØÅ]|\.$)"
)


_NAEVN_VERB = vocab.NAEVN_VERB_RX


def _split_emne(rest: str) -> tuple[str | None, str | None]:
    """rest = tekst efter 'afgørelse'. Returnerer (dato_tekst_streng, emne)."""
    m = re.match(r"\s+(?:af|fra|dateret|truffet)\s+", rest)
    dato = None
    tail = rest
    if m:
        dm = DATO_TEKST.match(rest, m.end()) or DATO_NUM.match(rest, m.end())
        if dm:
            dato = dm.group(0)
            tail = rest[dm.end():]
        else:
            tail = rest[m.end():]
    mm = re.match(r"\s*(?:om|vedrørende|angående)\s*,?\s*(?:at\s+)?", tail)
    if not mm:
        return dato, None
    emne = tail[mm.end():]
    e = _ENDE.search(emne)
    if e:
        emne = emne[: e.start()]
    emne = re.sub(r"\s+", " ", emne).strip(" ,.;:")
    emne = re.sub(r"\s+opsættende\s+virkning$", "", emne)
    if len(emne) > 300:
        emne = emne[:300].rsplit(" ", 1)[0].rstrip(" ,;:") + "…"
    return dato, (emne or None)


def _myn_ok(navn: str) -> bool:
    if len(navn) > 90 or len(navn) < 4:
        return False
    low = navn.lower()
    if any(w in low.split() for w in ("afgørelse", "nævnet", "klagen", "klage", "sagen", "indirekte")):
        return False
    if re.match(rf"^{vocab.NAEVN_RX}", navn):
        return False
    if "[" in navn or "§" in navn:
        return False
    ok = {"og", "for", "i", "af", "på", "del", "dels", "nordlig", "østlig", "vestlig", "sydlig", "nu", "ved", "de", "den", "by-", "samt", "kommuners"}
    def _lav_ok(t: str) -> bool:
        tl = t.lower()
        return (
            tl in ok or tl.endswith("-") or tl in ("kommune", "amt", "regionskommune")
            or any(tl.endswith(k) for k in vocab.GENITIV_ORD)
        )

    if any(t[0].islower() and not _lav_ok(t) for t in navn.split()):
        return False
    # skal ligne en myndighed: kendt type eller indeholde typiske ord
    return True


def _trim_genitiv(navn: str) -> str:
    """Afkort efter første genitiv-ord ('Faxe Kommunes tidsbegrænsede' → 'Faxe Kommunes')."""
    toks = navn.split(" ")
    for i, t in enumerate(toks):
        tl = t.lower()
        if any(tl.endswith(k) for k in vocab.GENITIV_ORD):
            return " ".join(toks[: i + 1])
    return navn


def _split_myndigheder(navn: str) -> list[str]:
    """'Rebild Kommune, Vesthimmerlands Kommune og Mariagerfjord Kommune' → tre navne."""
    if len(re.findall(r"[Kk]ommune", navn)) < 2:
        return [navn]
    parts = [p.strip() for p in re.split(r",\s*|\s+og\s+", navn) if p.strip()]
    kom = [p for p in parts if re.search(r"[Kk]ommune\w*$", p)]
    return kom or [navn]


def _from_text(text: str) -> list[PaaklagetRef]:
    out: list[PaaklagetRef] = []
    # find alle forekomster ved at splitte på preceder igen i resten (flere afgørelser pr. afsnit)
    pos = 0
    while pos < len(text):
        m = PAAKLAGET_RE.search(text, pos)
        if not m:
            break
        navn = re.sub(rf"^{vocab.NAEVN_RX}\s+", "", m.group("myn"))
        if m.group("nu"):
            navn = m.group("nu")
        else:
            navn = _trim_genitiv(navn)
        rest = m.group("rest")
        # begræns 'rest' til næste preceder-forekomst så emnet ikke løber ind i næste afgørelse
        nxt = re.search(rf",?\s+(?:og|samt)\s+(?=(?:ophæver|stadfæster|ændrer|hjemviser|giver|afviser)\b)", rest)
        seg = rest[: nxt.start()] if nxt else rest
        advance = m.end("myn")
        dato_s, emne = _split_emne(seg)
        dato = parse_dato(dato_s) if dato_s else None
        for part in _split_myndigheder(navn):
            if _myn_ok(part):
                out.append(PaaklagetRef(myndighed=normalize_myndighed(part), dato=dato, emne=emne))
        pos = advance if not nxt else m.start("rest") + nxt.end()
    return out


def _dedupe(refs: list[PaaklagetRef]) -> list[PaaklagetRef]:
    seen: set[tuple[str, str | None, str | None]] = set()
    out: list[PaaklagetRef] = []
    for r in refs:
        k = (r.myndighed.key, r.dato, r.emne)
        if k in seen:
            continue
        seen.add(k)
        out.append(r)
    # slå poster uden emne sammen med en post med samme (myndighed, dato) der har emne
    final: list[PaaklagetRef] = []
    for r in out:
        if r.emne is None and any(o is not r and o.myndighed.key == r.myndighed.key and o.dato == r.dato and o.emne for o in out):
            continue
        final.append(r)
    return final


def _is_modern(doc: ParsedDoc) -> bool:
    return any("har truffet afgørelse efter" in p or "har truffet afgørelse i" in p for p in doc.indledning[:3])


_GAMMEL_SUBJEKT = re.compile(
    r"\b(?P<myn>(?:[A-ZÆØÅ][\wæøå\-]+\s+)?[A-ZÆØÅ][\wæøå\-]+(?:s)?\s+(?:Amt|Kommune|kommune|amt))\b"
    r"(?:\s+\([^)]*\))?\s+(?:havde|har|har\s+bl\.a\.|meddelte|afslog|påbød|godkendte|vedtog|traf|tillod|gav|afviste|nægtede|besluttede|stadfæstede)\b"
)
_GAMMEL_KLAGE = re.compile(
    r"\b(?P<myn>(?:[A-ZÆØÅ][\wæøå\-]+\s+)?[A-ZÆØÅ][\wæøå\-]+(?:s)?\s+(?:Amt|Kommune))s?\s+(?:afgørelse|beslutning|tilladelse|påbud|afslag|godkendelse)"
)


def extract_paaklagede(doc: ParsedDoc, titel: str) -> list[PaaklagetRef]:
    """Påklagede afgørelser (myndighed, dato, emne) fra indledningen; fallback til hele teksten/ældre prosa."""
    modern = _is_modern(doc)
    # 1) indledningen (afsnit der er en afgørelsessætning)
    refs: list[PaaklagetRef] = []
    for p in doc.indledning[:10]:
        if re.match(rf"^{_NAEVN_VERB}", p):
            refs.extend(_from_text(p))
    # 2) modernisering: nævnets afgørelsessætning kan stå efter første overskrift (mid-æra)
    if not refs:
        for a in doc.afsnit[:40]:
            if a.type != "h" and re.match(rf"^{_NAEVN_VERB}", a.tekst):
                refs.extend(_from_text(a.tekst))
    refs = _dedupe(refs)
    if refs:
        return refs
    # 3) "<Myndighed> afgørelse af <dato>" i de første afsnit (mid-æra: "Ved skrivelse af … har De påklaget Svendborg Kommunes afgørelse af …")
    head = [a.tekst for a in doc.afsnit[:25] if a.type != "h"]
    for p in head:
        for m in FALLBACK_RE.finditer(p):
            navn = m.group("myn")
            if not _myn_ok(navn):
                continue
            tail = p[m.end("dato"):]
            _, emne = _split_emne(" af " + m.group("dato") + tail)
            refs.append(PaaklagetRef(myndighed=normalize_myndighed(navn), dato=parse_dato(m.group("dato")), emne=emne))
        if refs:
            break
    refs = _dedupe(refs)
    if refs:
        return refs[:3]
    # 4) ældre prosa: "Roskilde Amt havde truffet afgørelse", "klage over Fyns Amts afgørelse"
    for p in head:
        m = _GAMMEL_KLAGE.search(p) or _GAMMEL_SUBJEKT.search(p)
        if m:
            navn = m.group("myn")
            if _myn_ok(navn) and navn.split()[0] not in ("Naturklagenævnet",):
                refs.append(PaaklagetRef(myndighed=normalize_myndighed(navn), dato=None, emne=None))
        if len(refs) >= 2:
            break
    refs = _dedupe(refs)
    # 5) sidste udvej: eneste kommune i titlen ("... i Odense Kommune") når teksten ellers kun nævner kommunen
    return refs[:3]
