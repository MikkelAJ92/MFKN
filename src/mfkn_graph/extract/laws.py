"""Retskilder: hjemmel, §-henvisninger, retsakter og udgaver (DESIGN §4.5, §6 trin 1, 5, 6).

Offentlig grænseflade:

    extract_laws(doc)        -> (hjemmel, bestemmelser, retsakter, udgaver)
    normalize_retsakt(name)  -> (key, pænt navn, RetsaktType) | None
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from ..models import BestemmelseRef, HjemmelRef, RetsaktRef, UdgaveRef
from ..parse import ParsedDoc
from . import law_vocab as V

__all__ = ["extract_laws", "normalize_retsakt"]

_L = r"[\wæøåÆØÅ]"
_FN_MARK = re.compile(r"\s*\[\d{1,3}\]")
_EU_TYPER = {"direktiv", "forordning", "konvention"}


def normalize_retsakt(name: str) -> tuple[str, str, str] | None:
    """'miljøbeskyttelseslovens' -> ('miljøbeskyttelsesloven', 'Miljøbeskyttelsesloven', 'lov')."""
    return V.normalize_retsakt_navn(name)


# ---------------------------------------------------------------------------
# Omtaler af retsakter
# ---------------------------------------------------------------------------

def _titel_alt(prefix: str, tabel: list[tuple[str, str]], gruppe: str) -> str:
    alts = [f"(?P<{gruppe}{i}>(?i:{p}))" for i, (_k, p) in enumerate(tabel)]
    return prefix + r"\s+om\s+(?:" + "|".join(alts) + r")(?![\wæøåÆØÅ])"


_EU_RE = (
    r"(?P<eu>(?:(?:Europa-Parlamentets\s+og\s+)?Rådets\s+|Kommissionens\s+)?(?:gennemførelses)?"
    r"(?P<eutyp>(?i:direktiv|forordning))(?:et|en)?\s*(?:\(\s*(?:EU|EF|EØF)\s*\)\s*)?(?:nr\.?\s*)?"
    r"(?P<eunr>\d{2,4}/\d{1,4})(?:/(?:EU|EF|EØF|EEC))?)"
)
_LOV_TITEL = _titel_alt(r"(?:[Ll]ov(?:bekendtgørelse)?)", V.LOV_TITLER, "lt")
_BEK_TITEL = _titel_alt(r"[Bb]ekendtgørelse", V.BEK_TITLER, "bt")
_DEM = (
    r"(?P<dem>(?<![\wæøåÆØÅ-])(?:(?:samme|denne|nævnte|ovennævnte)\s+"
    r"(?:lov|lovs|loven|lovens|bekendtgørelse|bekendtgørelsen|bekendtgørelsens|bekendtgørelses|direktiv|direktivet|direktivets)"
    r"|loven|lovens|bekendtgørelsen|bekendtgørelsens|direktivet|direktivets)(?![\wæøåÆØÅ]))"
)
_WORD = (
    r"(?<![\wæøåÆØÅ-])(?P<word>[A-Za-zÆØÅæøå][\wæøåÆØÅ]*(?:-[\wæøåÆØÅ]+)*?-?"
    r"(?:lovens|loven|lov|bekendtgørelsens|bekendtgørelsen|bekendtgørelse|direktivets|direktivet|direktiv|"
    r"konventionens|konventionen|konvention|forordningens|forordningen|forordning|vejledningens|vejledningen))"
    r"(?![\wæøåÆØÅ])"
)
_MENTION_RE = re.compile("|".join([_EU_RE, _LOV_TITEL, _BEK_TITEL, _DEM, _WORD]))


@dataclass
class Mention:
    start: int
    end: int
    key: str | None  # None = uopløst demonstrativ
    typ: str  # RetsaktType
    genitiv: bool = False
    dem: bool = False


def _dem_type(txt: str) -> str:
    t = txt.lower()
    if "bekendtgørelse" in t:
        return "bekendtgoerelse"
    if "direktiv" in t:
        return "direktiv"
    return "lov"


def _find_mentions(text: str) -> list[Mention]:
    out: list[Mention] = []
    for m in _MENTION_RE.finditer(text):
        if m.group("eu"):
            typ = m.group("eutyp").lower()
            key = V.eu_key(m.group("eunr"), typ)
            out.append(Mention(m.start(), m.end(), key, V.type_for_key(key)))
            continue
        gname = next((n for n, v in m.groupdict().items() if v and n[:2] in ("lt", "bt") and n[2:].isdigit()), None)
        if gname:
            tabel = V.LOV_TITLER if gname.startswith("lt") else V.BEK_TITLER
            key = tabel[int(gname[2:])][0]
            out.append(Mention(m.start(), m.end(), key, V.type_for_key(key)))
            continue
        if m.group("dem"):
            out.append(Mention(m.start(), m.end(), None, _dem_type(m.group("dem")), dem=True,
                               genitiv=m.group("dem").lower().endswith(("s", "ens"))))
            continue
        word = m.group("word")
        key = V.normalize_ord(word)
        if key:
            out.append(Mention(m.start(), m.end(), key, V.type_for_key(key),
                               genitiv=word.lower().endswith(("lovens", "bekendtgørelsens", "direktivets",
                                                              "konventionens", "forordningens", "vejledningens"))))
    return out


# ---------------------------------------------------------------------------
# §- og artikelhenvisninger
# ---------------------------------------------------------------------------

_PARA_NUM = re.compile(r"(\d{1,3})(?:([a-z])|\s([a-h]))?(?![\wæøåÆØÅ])")
_NUM = re.compile(r"\d+")


def _expand(a: int, b: int) -> list[str]:
    if b > a and b - a <= 9:
        return [str(i) for i in range(a, b + 1)]
    return [str(a), str(b)]


def _para_str(m: re.Match) -> str:
    return m.group(1) + (f" {m.group(2) or m.group(3)}" if (m.group(2) or m.group(3)) else "")


@dataclass
class Ref:
    kind: str  # "p" (§) | "a" (artikel)
    paras: list[str]
    stk: list[str]
    nr: list[str]
    start: int
    end: int
    key: str | None = None
    raw_start: int = 0


_STK = re.compile(r"\s*,?\s*(?:(?:og|samt|eller)\s+)?(?:jf\.\s*)?(?:stk\.|stykke)\s*(?=\d)", re.I)
_NR = re.compile(r"\s*,?\s*(?:(?:og|samt|eller)\s+)?nr\.\s*(?=\d)", re.I)
_LITRA = re.compile(r"\s*,?\s*(?:(?:og|samt|eller)\s+)?litra\s+[a-z](?![\wæøåÆØÅ])(?:\s*(?:,|og|-)\s*(?:litra\s+)?[a-z](?![\wæøåÆØÅ]))*", re.I)
_PKT = re.compile(r"\s*,?\s*\d+\.\s*(?:(?:og|-)\s*\d+\.\s*)?pkt\.?", re.I)
_PAREN = re.compile(r"\((\d{1,2})\)")


def _numlist(s: str, pos: int, allow_nr: bool = False) -> tuple[list[str], int]:
    """Tal, intervaller og 'x, y og z' fra pos. Stopper før '. pkt'."""
    m = _NUM.match(s, pos)
    if not m:
        return [], pos
    items: list[str] = []
    a = int(m.group())
    end = m.end()
    # interval?
    rm = re.compile(r"\s*[-–]\s*(\d+)(?!\d)").match(s, end)
    if rm:
        items += _expand(a, int(rm.group(1)))
        end = rm.end()
    else:
        items.append(str(a))
    cont = re.compile(
        r"\s*(?:,|og|samt|eller)\s+" + (r"(?:nr\.\s*)?" if allow_nr else "") + r"(\d+)(?!\d)(?!\.?\s*pkt)(?!\.\s*\d)", re.I)
    while True:
        cm = cont.match(s, end)
        if not cm:
            break
        a = int(cm.group(1))
        end = cm.end()
        rm = re.compile(r"\s*[-–]\s*(\d+)(?!\d)").match(s, end)
        if rm:
            items += _expand(a, int(rm.group(1)))
            end = rm.end()
        else:
            items.append(str(a))
    return items, end


def _parse_trailer(s: str, pos: int) -> tuple[list[str], list[str], int]:
    stk: list[str] = []
    nr: list[str] = []
    while True:
        m = _STK.match(s, pos)
        if m:
            items, e = _numlist(s, m.end())
            if items:
                stk += items
                pos = e
                continue
        m = _NR.match(s, pos)
        if m:
            items, e = _numlist(s, m.end(), allow_nr=True)
            if items:
                nr += items
                pos = e
                continue
        m = _LITRA.match(s, pos)
        if m:
            pos = m.end()
            continue
        m = _PKT.match(s, pos)
        if m:
            pos = m.end()
            continue
        break
    return stk, nr, pos


def _find_para_refs(s: str) -> list[Ref]:
    out: list[Ref] = []
    pos = 0
    for m in re.finditer(r"§§?", s):
        if m.start() < pos:
            continue
        plural = m.group() == "§§"
        p = m.end()
        while p < len(s) and s[p] in "  ":
            p += 1
        pm = _PARA_NUM.match(s, p)
        if not pm:
            continue
        end = pm.end()
        # "§ 25-tilladelse", "§ 3-områder": sammensætning, ikke en henvisning
        if end < len(s) and s[end] == "-" and end + 1 < len(s) and re.match(r"[A-Za-zæøåÆØÅ]", s[end + 1]):
            pos = end
            continue
        paras = [_para_str(pm)]
        while True:
            # interval "33-35"
            rm = re.compile(r"\s*[-–]\s*(\d{1,3})(?!\d)(?![\wæøåÆØÅ])").match(s, end)
            if rm and re.fullmatch(r"\d+", paras[-1]):
                paras = paras[:-1] + _expand(int(paras[-1]), int(rm.group(1)))
                end = rm.end()
                continue
            cm = re.compile(r"\s*(,|og|samt|eller)\s+(§§?\s*)?", re.I).match(s, end)
            if cm:
                explicit = bool(cm.group(2))
                conn = cm.group(1).lower()
                nm = _PARA_NUM.match(s, cm.end()) if (plural or explicit or conn != ",") else None
                if nm:
                    nxt = s[nm.end():nm.end() + 1]
                    nxt2 = s[nm.end() + 1:nm.end() + 2]
                    compound = nxt == "-" and re.match(r"[A-Za-zæøåÆØÅ]", nxt2 or " ")
                    punktum = (not (plural or explicit)) and re.match(r"\s*\.?\s*pkt|\.\s*\d", s[nm.end():nm.end() + 8])
                    if not compound and not punktum:
                        paras.append(_para_str(nm))
                        end = nm.end()
                        continue
            break
        stk, nr, end = _parse_trailer(s, end)
        out.append(Ref("p", paras, stk, nr, m.start(), end))
        pos = end
    return out


_ART = re.compile(r"(?<![\wæøåÆØÅ])(?:artikel|art\.)\s*(\d{1,3}[a-z]?)(?![\wæøåÆØÅ])", re.I)


def _find_art_refs(s: str) -> list[Ref]:
    out: list[Ref] = []
    pos = 0
    for m in _ART.finditer(s):
        if m.start() < pos:
            continue
        end = m.end()
        paras = [m.group(1).lower()]
        # "artikel 6, stk. 3 og 4", "artikel 6(3)"
        pm = _PAREN.match(s, end)
        stk: list[str] = []
        if pm:
            stk.append(pm.group(1))
            end = pm.end()
        s2, nr, end = _parse_trailer(s, end)
        stk += s2
        out.append(Ref("a", paras, stk, nr, m.start(), end))
        pos = end
    return out


# ---------------------------------------------------------------------------
# Opløsning af retsakt for hver henvisning
# ---------------------------------------------------------------------------

@dataclass
class _State:
    """Kontekst på tværs af afsnit til demonstrativer ('lovens', 'bekendtgørelsens')."""
    last_by_type: dict[str, str] = field(default_factory=dict)


_POST_GAP = re.compile(r"^\s*,?\s*(?:i|af)\s+$")
_CHAIN_GAP = re.compile(r"^\s*(?:,|og|samt|eller|jf\.|,\s*jf\.|og\s+jf\.)?\s*$", re.I)


def _is_dk(typ: str) -> bool:
    return typ in ("lov", "bekendtgoerelse")


def _resolve(text: str, state: _State) -> tuple[list[Mention], list[Ref]]:
    """Find retsakt-omtaler og §/artikel-henvisninger i ét afsnit og tildel retsakt til hver henvisning."""
    mentions = _find_mentions(text)
    refs = _find_para_refs(text) + _find_art_refs(text)
    refs.sort(key=lambda r: r.start)
    # 1) opløs demonstrativer sekventielt (state.last_by_type opdateres)
    for mn in mentions:
        if mn.dem:
            mn.key = state.last_by_type.get(mn.typ)
        if mn.key:
            state.last_by_type[mn.typ] = mn.key
    live = [mn for mn in mentions if mn.key]

    def want(ref: Ref, typ: str) -> bool:
        return _is_dk(typ) if ref.kind == "p" else typ in _EU_TYPER

    def explicit(ref: Ref) -> str | None:
        for mn in live:
            if mn.end <= ref.start and text[mn.end:ref.start].strip() == "" and want(ref, mn.typ):
                ref.raw_start = mn.start
                return mn.key
        for mn in live:
            if mn.start >= ref.end and not mn.genitiv and _POST_GAP.match(text[ref.end:mn.start]) \
                    and want(ref, mn.typ):
                ref.raw_start = ref.start
                return mn.key
        return None

    cur: dict[str, str | None] = {"p": None, "a": None}
    # sekventiel gennemgang i tekstrækkefølge
    events = sorted([(mn.start, 0, mn) for mn in live] + [(r.start, 1, r) for r in refs], key=lambda e: (e[0], e[1]))
    explicit_cache: dict[int, str | None] = {id(r): explicit(r) for r in refs}
    for i, (_pos, kind, obj) in enumerate(events):
        if kind == 0:
            if _is_dk(obj.typ):
                cur["p"] = obj.key
            elif obj.typ in _EU_TYPER:
                cur["a"] = obj.key
            continue
        ref: Ref = obj
        key = explicit_cache[id(ref)]
        if key is None:
            # kæde: "§ 26 og § 27 i havmiljøloven" -> bagud-tildeling fra næste henvisning
            nxt = next((r for r in refs if r.start >= ref.end and r.kind == ref.kind), None)
            if nxt is not None and _CHAIN_GAP.match(text[ref.end:nxt.start]) and explicit_cache.get(id(nxt)) \
                    and nxt.raw_start == nxt.start:  # nxt har efterstillet retsakt
                key = explicit_cache[id(nxt)]
            if key is None:
                key = cur[ref.kind]
            ref.raw_start = ref.start
        ref.key = key
        if key:
            cur[ref.kind] = key
    return mentions, refs


_GLUED = re.compile(r"(?<=[a-zæøå])\d{1,2}(?=[\s.,;)]|$)")


def _strip_marks(s: str) -> str:
    """Fjern fodnotemarkører: '[3]' og klistrede cifre som i 'lov om miljøbeskyttelse1.' (ældre afgørelser)."""
    return _GLUED.sub("", _FN_MARK.sub("", s))


# ---------------------------------------------------------------------------
# Hjemmel
# ---------------------------------------------------------------------------

_HJEMMEL_RE = re.compile(r"har\s+(?:herefter\s+|nu\s+|også\s+)?truffet\s+afgørelse\s+(?:efter|i\s+medfør\s+af)\s+", re.I)
_ABBR = {"nr", "stk", "jf", "pkt", "bl", "mv", "mfl", "fx", "osv", "ca", "m", "v"}


def _saetning_slut(s: str) -> int:
    for m in re.finditer(r"\.(?=\s+[A-ZÆØÅ]|\s*$)", s):
        w = re.search(r"([\wæøåÆØÅ]+)$", s[: m.start()])
        if w and w.group(1).lower() in _ABBR:
            continue
        return m.start()
    return len(s)


def _hjemmel(doc: ParsedDoc) -> list[HjemmelRef]:
    for a in doc.afsnit[:12]:
        m = _HJEMMEL_RE.search(a.tekst)
        if not m:
            continue
        # "jf. 91, stk. 1" (mangler §-tegn)
        raw_rest = re.sub(r"(\bjf\.\s+)(?=\d)", r"\1§ ", a.tekst[m.end():])
        # fodnotemarkører og deres position i den rensede tekst (bruges til fallback via fodnotens udgave)
        marks: list[tuple[int, int]] = []
        parts: list[str] = []
        last = 0
        plen = 0
        for fm in re.finditer(r"\s*\[(\d{1,3})\]", raw_rest):
            parts.append(raw_rest[last:fm.start()])
            plen += fm.start() - last
            marks.append((plen, int(fm.group(1))))
            last = fm.end()
        parts.append(raw_rest[last:])
        rest = _GLUED.sub("", "".join(parts))
        end = _saetning_slut(rest)
        rest = rest[:end]
        _mentions, refs = _resolve(rest, _State())
        out: list[HjemmelRef] = []
        for r in refs:
            if r.kind != "p":
                continue
            key = r.key
            if not key:
                # fallback: fodnotemarkøren lige efter henvisningen peger på lovbekendtgørelsen
                nxt = next((n for (pos, n) in marks if pos >= r.end - 1), None)
                if nxt is not None and nxt in doc.fodnoter:
                    u = _udgave(nxt, doc.fodnoter[nxt])
                    key = u.retsakt_key if u else None
            if not key:
                continue
            raw = rest[r.raw_start:r.end].strip()
            for p in r.paras:
                out.append(HjemmelRef(
                    retsakt_key=key, paragraf=p,
                    stk=",".join(r.stk) if r.stk else None,
                    nr=",".join(r.nr) if r.nr else None,
                    raw=raw,
                ))
        return out
    return []


# ---------------------------------------------------------------------------
# Udgaver fra fodnoter
# ---------------------------------------------------------------------------

_DK_UDG = re.compile(
    r"(?P<typ>Lovbekendtgørelse|Lov|Bekendtgørelsen?|Vejledning|Cirkulære)\s+nr\.?\s*(?P<nr>\d+)\s+af\s+"
    r"[a-z]?(?P<d>\d{1,2})\.?\s+(?P<m>" + V.MAANED_RE + r")\s+(?P<y>\d{4})"
    r"(?P<rest>.*)$",
    re.S | re.I,
)
_EU_UDG = re.compile(
    r"(?P<praef>(?:Europa-Parlamentets\s+og\s+)?Rådets\s+|Kommissionens\s+)?(?P<typ>direktiv|forordning)\s*"
    r"(?:\(\s*(?P<suf1>EU|EF|EØF)\s*\)\s*)?(?:nr\.?\s*)?(?P<nr>\d{2,4}/\d{1,4})(?:/(?P<suf2>EU|EF|EØF|EEC))?"
    r"(?:\s+af\s+(?P<d>\d{1,2})\.?\s+(?P<m>" + V.MAANED_RE + r")\s+(?P<y>\d{4}))?"
    r"(?P<rest>.*)$",
    re.S | re.I,
)
_TITEL_SLUT = re.compile(
    r"\s+(?:som\s+(?:senest|bl\.\s?a\.|ændret|nu\s+ændret)|senest\s+ændret|med\s+senere|jf\.)|,\s*jf\.|"
    r"\.(?=\s|$)|;|\s+\(se\s|,\s*(?:bilag|tabel|pkt|afsnit|kapitel|punkt|§)\b",
    re.I,
)


def _titel(rest: str) -> str | None:
    rest = _FN_MARK.sub("", rest).strip().lstrip(",").strip()
    if not re.match(r"(?i)om\s", rest):
        return None
    end = len(rest)
    for m in _TITEL_SLUT.finditer(rest):
        if m.group().startswith("."):
            w = re.search(r"([\wæøåÆØÅ.]+)$", rest[: m.start()])
            if w and w.group(1).lower() in ("mv", "m.v", "bl.a", "f.eks", "m.fl", "mfl", "osv", "bl", "m"):
                continue
        end = m.start()
        break
    t = rest[:end].strip().rstrip(".,;").strip()
    if re.search(r"\s(?:mv|m\.v|bl\.a)$", t):
        t += "."
    return t[:300] or None


_UDG_TYPE = {"lovbekendtgørelse": "LBK", "lov": "LOV", "bekendtgørelse": "BEK", "bekendtgørelsen": "BEK",
             "vejledning": "VEJ", "cirkulære": "CIR"}


def _udgave(n: int, txt: str) -> UdgaveRef | None:
    cands: list[tuple[int, UdgaveRef]] = []
    m = _DK_UDG.search(txt)
    if m:
        typ = _UDG_TYPE[m.group("typ").lower()]
        nummer = m.group("nr")
        dato = V.parse_dato(m.group("d"), m.group("m"), m.group("y"))
        rest = m.group("rest")
        # "Bekendtgørelse nr. 1757 af … af lov om miljøbeskyttelse" = i realiteten en lovbekendtgørelse
        am = re.match(r"\s*,?\s*af\s+(lov\s+om\s+|(?=\w+loven\b))", rest, re.I)
        if am:
            rest = "om " + rest[am.end():]
            if typ == "BEK" and am.group(1).strip():
                typ = "LBK"
        titel = _titel(rest)
        cands.append((m.start(), UdgaveRef(
            key=f"{typ}-{nummer}-{m.group('y')}", type=typ, nummer=nummer, dato=dato, titel=titel,
            retsakt_key=V.titel_til_key(titel, typ), fodnote=n)))
    m = _EU_UDG.search(txt)
    if m:
        typ = "DIR" if m.group("typ").lower() == "direktiv" else "FORORDNING"
        suf = (m.group("suf1") or m.group("suf2") or "").upper()
        base = m.group("nr")
        if not suf and typ == "DIR":
            yr = base.split("/")[0]
            if len(yr) == 2:
                suf = "EØF" if int(yr) <= 92 else "EF"
            else:
                suf = "EF" if int(yr) <= 2009 else "EU"
        key_nr = f"{base}/{suf}" if suf else base
        dato = V.parse_dato(m.group("d"), m.group("m"), m.group("y")) if m.group("d") else None
        titel = _titel(m.group("rest"))
        rk = V.eu_key(base) if typ == "DIR" else None
        if rk and rk.startswith("direktiv-"):
            rk = None
        cands.append((m.start(), UdgaveRef(
            key=f"{typ}-{key_nr}", type=typ, nummer=key_nr, dato=dato, titel=titel,
            retsakt_key=rk, fodnote=n)))
    if not cands:
        return None
    cands.sort(key=lambda c: c[0])
    return cands[0][1]


# ---------------------------------------------------------------------------
# Hovedfunktion
# ---------------------------------------------------------------------------

def _uddrag(text: str, start: int, end: int, n: int = 300) -> str:
    if len(text) <= n:
        return text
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


def extract_laws(doc: ParsedDoc) -> tuple[list[HjemmelRef], list[BestemmelseRef], list[RetsaktRef], list[UdgaveRef]]:
    hjemmel = _hjemmel(doc)

    state = _State()
    best: dict[tuple[str, str], BestemmelseRef] = {}
    retsakt_antal: dict[str, int] = {}
    for a in doc.afsnit:
        text = _strip_marks(a.tekst)
        mentions, refs = _resolve(text, state)
        for mn in mentions:
            if mn.key and not mn.dem:
                retsakt_antal[mn.key] = retsakt_antal.get(mn.key, 0) + 1
        for r in refs:
            if not r.key:
                continue
            for p in r.paras:
                paragraf = f"art. {p}" if r.kind == "a" else p
                k = (r.key, paragraf)
                b = best.get(k)
                if b is None:
                    b = best[k] = BestemmelseRef(retsakt_key=r.key, paragraf=paragraf, stk=[], antal=0,
                                                 uddrag=_uddrag(text, r.raw_start, r.end))
                b.antal += 1
                for s in r.stk:
                    if s not in b.stk:
                        b.stk.append(s)

    retsakter = [
        RetsaktRef(key=k, navn=V.pretty_navn(k), type=V.type_for_key(k), antal=n)
        for k, n in sorted(retsakt_antal.items(), key=lambda kv: (-kv[1], kv[0]))
    ]

    udgaver: list[UdgaveRef] = []
    seen: set[tuple[str, int]] = set()
    for n, txt in sorted(doc.fodnoter.items()):
        u = _udgave(n, txt)
        if u and (u.key, n) not in seen:
            seen.add((u.key, n))
            udgaver.append(u)
    return hjemmel, list(best.values()), retsakter, udgaver
