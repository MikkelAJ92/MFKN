"""Domænefunktioner (MCP-værktøjerne) over MFKN-grafen — ren Python, testbar uden MCP.

Alle funktioner returnerer JSON-serialiserbare dicts. Alle Cypher-forespørgsler er faste strenge med
parametre; brugerinput bliver aldrig sammensat ind i Cypher. Ukendte filterværdier giver en hjælpsom
besked (med forslag) i stedet for en tom liste, og ingen hits giver `{resultater: [], bemaerkning: ...}`.
"""
from __future__ import annotations

import calendar
import difflib
import functools
import logging
import re
import time
from collections import Counter, defaultdict
from typing import Any, Callable

from .. import config
from ..extract.laws import normalize_retsakt
from ..models import bestemmelse_key
from . import db
from .format import AFG_KORT_RETURN, afg_kort, afkort, snippet

# Praksistolkning er valgfri; før den er indlæst giver forespørgsler om ikke-eksisterende labels/properties blot støj
logging.getLogger("neo4j.notifications").setLevel(logging.ERROR)

MAX_LIMIT = 50
DEFAULT_LIMIT = 10

__all__ = [
    "soeg_afgoerelser", "lignende_sager", "hent_afgoerelse", "praksis_for_bestemmelse",
    "relaterede_afgoerelser", "praksis_for_omraade", "statistik", "vokabular", "citerede_domme",
    "praksislinjer", "hent_praksislinje", "soeg_retsspoergsmaal",
    "lucene_escape", "lucene_queries", "parse_bestemmelse", "parse_omraade", "parse_dato",
    "clear_cache",
]


# ---------------------------------------------------------------------------
# Hjælpere: fejl, limit, datoer, normalisering
# ---------------------------------------------------------------------------

class _Hjaelp(Exception):
    """Brugerinput der ikke kan bruges — beskeden forklarer hvorfor og foreslår rettelser."""

    def __init__(self, besked: str, **ekstra: Any):
        super().__init__(besked)
        self.besked = besked
        self.ekstra = ekstra


def _tom(besked: str, **ekstra: Any) -> dict[str, Any]:
    return {"antal_i_alt": 0, "resultater": [], "bemaerkning": besked, **ekstra}


def _safe(fn: Callable) -> Callable:
    """Oversæt brugerfejl og databasefejl til svar Claude kan forstå (i stedet for stacktraces)."""

    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except _Hjaelp as h:
            return _tom(h.besked, **h.ekstra)
        except db.DatabaseError as e:
            return {"fejl": str(e), "resultater": []}
        except db.QueryError as e:
            db.log(f"Forespørgselsfejl i {fn.__name__}: {e}")
            return {"fejl": f"Neo4j afviste forespørgslen: {afkort(str(e), 300)}", "resultater": []}

    return wrapper


def _limit(limit: Any, default: int = DEFAULT_LIMIT, maximum: int = MAX_LIMIT) -> int:
    try:
        n = int(limit)
    except (TypeError, ValueError):
        n = default
    return max(1, min(n, maximum))


def _norm(s: Any) -> str:
    """Case-insensitiv sammenligningsform: 'Aarhus' == 'Århus', mellemrum samlet."""
    s = re.sub(r"\s+", " ", str(s or "")).strip().lower()
    return s.replace("aa", "å")


def _liste(value: Any) -> list[str]:
    """'a, b; c' | ['a','b'] -> ['a','b','c']."""
    if value is None:
        return []
    if isinstance(value, (list, tuple, set)):
        parts = [str(v) for v in value]
    else:
        parts = re.split(r"[;|,]", str(value))
    return [p.strip() for p in parts if p and p.strip()]


_DATO_DMY = re.compile(r"^(\d{1,2})[-/.](\d{1,2})[-/.](\d{4})$")


def parse_dato(s: Any, slut: bool = False) -> str | None:
    """'2020' -> '2020-01-01' (eller '2020-12-31' hvis slut), '2020-03' -> måned, '15-03-2020' -> ISO."""
    if s is None or str(s).strip() == "":
        return None
    t = str(s).strip()
    m = re.fullmatch(r"(\d{4})(?:-(\d{1,2})(?:-(\d{1,2}))?)?", t)
    if m:
        y, mo, d = int(m.group(1)), m.group(2), m.group(3)
    else:
        m2 = _DATO_DMY.match(t)
        if not m2:
            raise _Hjaelp(f"Ugyldig dato '{s}'. Brug formatet ÅÅÅÅ, ÅÅÅÅ-MM eller ÅÅÅÅ-MM-DD (fx '2020-01-01').")
        d, mo, y = m2.group(1), m2.group(2), int(m2.group(3))
    try:
        if mo is None:
            return f"{y:04d}-12-31" if slut else f"{y:04d}-01-01"
        mo_i = int(mo)
        if not 1 <= mo_i <= 12:
            raise ValueError
        if d is None:
            dag = calendar.monthrange(y, mo_i)[1] if slut else 1
        else:
            dag = int(d)
            calendar.monthrange(y, mo_i)  # validér måned
            if not 1 <= dag <= calendar.monthrange(y, mo_i)[1]:
                raise ValueError
        return f"{y:04d}-{mo_i:02d}-{dag:02d}"
    except ValueError:
        raise _Hjaelp(f"Ugyldig dato '{s}'. Brug formatet ÅÅÅÅ, ÅÅÅÅ-MM eller ÅÅÅÅ-MM-DD.") from None


# ---------------------------------------------------------------------------
# Vokabular (cachet) og fleksibel værdi-matching
# ---------------------------------------------------------------------------

MYNDIGHEDSTYPER = ["kommune", "styrelse", "direktorat", "region", "amt", "fredningsnaevn", "ministerium", "andet"]
VOKABULAR_TYPER = ["lovomraader", "emner", "udfald", "myndighedstyper", "retsakter", "klagertyper"]

# Aliaser for lovområder (alt andet løses ved delstreng)
_LOV_ALIAS = {
    "vvm": ["Miljøvurdering af konkrete projekter"],
    "miljøvurdering af projekter": ["Miljøvurdering af konkrete projekter"],
    "smv": ["Miljøvurdering af planer og programmer"],
    "mbl": ["Miljøbeskyttelsesloven"],
    "hml": ["Havmiljøloven"],
    "nbl": ["NBL - øvrige", "NBL - beskyttede naturtyper"],
    "§ 3": ["NBL - beskyttede naturtyper"],
    "§3": ["NBL - beskyttede naturtyper"],
    "jfl": ["Jordforureningsloven"],
    "vfl": ["Vandforsyningsloven"],
    "vandplan": ["Miljømålsloven og vandplanlægningsloven"],
    "vandområdeplan": ["Miljømålsloven og vandplanlægningsloven"],
}
_UDFALD_MEDHOLD = {"medhold for klager", "medhold til klager", "klager fik medhold", "klagers medhold",
                   "medhold_for_klager", "medhold til klagerne"}


CACHE_TTL = 300.0  # sekunder før vokabular/metadata genindlæses automatisk (så ny load ikke kræver MCP-genstart)


def _ttl_cache(ttl: float = CACHE_TTL) -> Callable:
    """Enkel nul-arguments cache med TTL og `.cache_clear()` (kompatibel med lru_cache-tests)."""
    def deco(fn: Callable) -> Callable:
        state: dict[str, Any] = {"ts": 0.0, "val": None, "set": False}

        @functools.wraps(fn)
        def wrapper():
            now = time.monotonic()
            if state["set"] and (now - state["ts"]) < ttl:
                return state["val"]
            val = fn()
            state["val"], state["ts"], state["set"] = val, now, True
            return val

        def cache_clear() -> None:
            state["set"], state["val"], state["ts"] = False, None, 0.0

        wrapper.cache_clear = cache_clear  # type: ignore[attr-defined]
        return wrapper

    return deco


@_ttl_cache()
def _vocab() -> dict[str, Any]:
    lov = db.read("MATCH (l:Lovomraade) RETURN l.navn AS navn, count{(l)<-[:I_LOVOMRAADE]-()} AS antal "
                  "ORDER BY antal DESC, navn")
    emner = db.read("MATCH (e:Emne) RETURN e.navn AS navn, e.kategori AS kategori, count{(e)<-[:HAR_EMNE]-()} AS antal "
                    "ORDER BY antal DESC, navn")
    udfald = db.read("MATCH (u:Udfald) RETURN u.navn AS navn, u.medhold_for_klager AS medhold_for_klager, "
                     "u.kategori AS kategori, count{(u)<-[:HAR_UDFALD]-()} AS antal ORDER BY antal DESC")
    myn = db.read("MATCH (m:Myndighed) RETURN m.key AS key, m.navn AS navn, m.type AS type, "
                  "count{(m)<-[:PAAKLAGET_AFGOERELSE_FRA]-()} AS antal ORDER BY antal DESC")
    kom = db.read("MATCH (k:Kommune) RETURN k.navn AS navn ORDER BY navn")
    oms = db.read("MATCH (o:Omraade) RETURN o.key AS key, o.type AS type, o.nr AS nr, o.navn AS navn, "
                  "count{(o)<-[:VEDROERER_OMRAADE]-()} AS antal")
    klager = db.read("MATCH (k:KlagerType) RETURN k.navn AS navn, count{(k)<-[:KLAGET_AF]-()} AS antal "
                     "ORDER BY antal DESC, navn")
    return {"lov": lov, "emner": emner, "udfald": udfald, "myn": myn, "kommuner": [k["navn"] for k in kom],
            "omraader": oms, "klagertyper": klager}


def clear_cache() -> None:
    """Glem cachet vokabular (bruges af tests og efter ny load)."""
    _vocab.cache_clear()
    _retsakt_cache.cache_clear()
    _praksis_meta_cache.cache_clear()


def _forslag(vaerdi: str, kandidater: list[str], n: int = 4) -> list[str]:
    v = _norm(vaerdi)
    by_norm = {_norm(k): k for k in kandidater}
    ud: list[str] = []
    # fælles prefiks >= 4 tegn
    for nk, k in by_norm.items():
        if len(v) >= 4 and (nk[:4] == v[:4]) and k not in ud:
            ud.append(k)
    for nk in difflib.get_close_matches(v, list(by_norm), n=n, cutoff=0.5):
        if by_norm[nk] not in ud:
            ud.append(by_norm[nk])
    # ord-for-ord (fx 'solcelleparker' ~ 'solcelleanlæg' via fælles stamme)
    for nk, k in by_norm.items():
        for w in re.split(r"[\s/()-]+", nk):
            if len(w) >= 5 and len(v) >= 5 and (w[:5] == v[:5]) and k not in ud:
                ud.append(k)
    return ud[:n]


def _match_vaerdi(vaerdi: Any, kandidater: list[str], hvad: str, vokabular_type: str | None,
                  alias: dict[str, list[str]] | None = None, eksakt_foerst: bool = True) -> list[str]:
    """Løs bruger-input (evt. kommasepareret) til eksakte navne: eksakt > delstreng > stamme.

    eksakt_foerst=False: alle delstreng-match (fx udfald 'ophævelse' -> 'Ophævelse' OG 'Ophævelse og hjemvisning')."""
    res: list[str] = []
    for v in _liste(vaerdi):
        nv = _norm(v)
        if alias and nv in alias:
            res += [a for a in alias[nv] if a in kandidater]
            continue
        exact = [k for k in kandidater if _norm(k) == nv]
        if exact and eksakt_foerst:
            res += exact
            continue
        sub = [k for k in kandidater if nv in _norm(k)]
        if sub:
            res += sub
            continue
        if len(nv) >= 5:
            stamme = nv[: max(4, len(nv) - 2)]
            st = [k for k in kandidater if stamme in _norm(k)]
            if st:
                res += st
                continue
        forslag = _forslag(v, kandidater)
        gyldige = kandidater[:20]
        tip = f" Mente du: {', '.join(repr(f) for f in forslag)}?" if forslag else ""
        pegepind = f" Se alle gyldige værdier med vokabular('{vokabular_type}')." if vokabular_type else ""
        raise _Hjaelp(
            f"Ukendt {hvad}: '{v}'.{tip} Gyldige værdier (uddrag): {'; '.join(gyldige)}.{pegepind}",
            ukendt_vaerdi=v, forslag=forslag,
        )
    return list(dict.fromkeys(res))


def _filters(lovomraade=None, emne=None, udfald=None, myndighed=None, kommune=None,
             fra_dato=None, til_dato=None, klagertype=None) -> tuple[dict[str, Any], dict[str, Any]]:
    """Valider/løs filtre -> (Cypher-parametre, læsbar beskrivelse af hvad der blev matchet)."""
    p: dict[str, Any] = {"lov": None, "emne": None, "udfald": None, "myn": None, "kommune": None,
                         "fra": None, "til": None, "klager": None}
    beskr: dict[str, Any] = {}
    need_vocab = any(x not in (None, "", []) for x in (lovomraade, emne, udfald, myndighed, kommune, klagertype))
    voc = _vocab() if need_vocab else None
    if lovomraade not in (None, "", []):
        names = [r["navn"] for r in voc["lov"]]
        p["lov"] = _match_vaerdi(lovomraade, names, "lovområde", "lovomraader", _LOV_ALIAS)
        beskr["lovomraade"] = p["lov"]
    if emne not in (None, "", []):
        names = [r["navn"] for r in voc["emner"]]
        p["emne"] = _match_vaerdi(emne, names, "emne", "emner", eksakt_foerst=False)
        beskr["emne"] = p["emne"]
    if udfald not in (None, "", []):
        flagged = [r["navn"] for r in voc["udfald"] if r["medhold_for_klager"] is True]
        names = [r["navn"] for r in voc["udfald"]]
        res: list[str] = []
        for v in _liste(udfald):
            if _norm(v) in _UDFALD_MEDHOLD:
                res += flagged
            elif _norm(v) in ("ikke medhold til klager", "klager fik ikke medhold"):
                res += [r["navn"] for r in voc["udfald"] if r["medhold_for_klager"] is False]
            else:
                # 'ophævelse' skal ramme både 'Ophævelse' og 'Ophævelse og hjemvisning'; 'medhold' kun 'Medhold'
                res += _match_vaerdi(v, names, "udfald", "udfald", eksakt_foerst=_norm(v) in ("medhold", "ikke medhold"))
        p["udfald"] = list(dict.fromkeys(res))
        beskr["udfald"] = p["udfald"]
    if myndighed not in (None, "", []):
        by_navn: dict[str, list[str]] = defaultdict(list)
        for r in voc["myn"]:
            by_navn[r["navn"]].append(r["key"])
        navne = list(by_navn)
        try:
            matched = _match_vaerdi(myndighed, navne, "myndighed (den påklagede myndighed)", None)
        except _Hjaelp as h:
            # evt. en myndighedstype ('kommune', 'styrelse')
            typer = [t for t in MYNDIGHEDSTYPER if _norm(t) == _norm(myndighed)]
            if not typer:
                raise
            matched = [r["navn"] for r in voc["myn"] if r["type"] == typer[0]]
        p["myn"] = [k for n in matched for k in by_navn[n]]
        beskr["myndighed"] = matched if len(matched) <= 6 else matched[:6] + [f"… (+{len(matched) - 6})"]
    if kommune not in (None, "", []):
        navne = voc["kommuner"]
        basis = [re.sub(r"\s+kommune$", "", _norm(v)) for v in _liste(kommune)]
        matched = _match_vaerdi(basis, navne, "kommune", None)
        p["kommune"] = matched
        beskr["kommune"] = matched
    if klagertype not in (None, "", []):
        k_navne = [r["navn"] for r in voc.get("klagertyper") or []]
        if not k_navne:
            raise _Hjaelp("Grafen indeholder endnu ingen klagertyper (kræver indlæst praksistolkning via 'mfkn-graph load-praksis').")
        p["klager"] = _match_vaerdi(klagertype, k_navne, "klagertype", "klagertyper")
        beskr["klagertype"] = p["klager"]
    p["fra"] = parse_dato(fra_dato)
    p["til"] = parse_dato(til_dato, slut=True)
    if p["fra"]:
        beskr["fra_dato"] = p["fra"]
    if p["til"]:
        beskr["til_dato"] = p["til"]
    return p, beskr


#: WHERE-betingelse (kræver `a` bundet og alle parametre fra _filters). Kun faste mønstre.
FILTER = """(
  ($lov IS NULL OR EXISTS { (a)-[:I_LOVOMRAADE]->(l:Lovomraade) WHERE l.navn IN $lov })
  AND ($emne IS NULL OR EXISTS { (a)-[:HAR_EMNE]->(e:Emne) WHERE e.navn IN $emne })
  AND ($udfald IS NULL OR EXISTS { (a)-[:HAR_UDFALD]->(u:Udfald) WHERE u.navn IN $udfald })
  AND ($myn IS NULL OR EXISTS { (a)-[:PAAKLAGET_AFGOERELSE_FRA]->(m:Myndighed) WHERE m.key IN $myn })
  AND ($kommune IS NULL OR EXISTS { (a)-[:I_KOMMUNE]->(k:Kommune) WHERE k.navn IN $kommune }
       OR EXISTS { (a)-[:PAAKLAGET_AFGOERELSE_FRA]->(:Myndighed)-[:ER_KOMMUNE]->(k2:Kommune)
                   WHERE k2.navn IN $kommune })
  AND ($klager IS NULL OR EXISTS { (a)-[:KLAGET_AF]->(kt:KlagerType) WHERE kt.navn IN $klager })
  AND ($fra IS NULL OR a.dato >= date($fra))
  AND ($til IS NULL OR a.dato <= date($til))
)"""


# ---------------------------------------------------------------------------
# Lucene (fuldtekst)
# ---------------------------------------------------------------------------

_LUCENE_SPECIAL = set('+-&|!(){}[]^"~*?:\\/')
_OPS = {"AND", "OR", "NOT"}
_TOKEN = re.compile(r'"[^"]*"|\S+')


def _esc_token(tok: str) -> str:
    out = []
    for i, ch in enumerate(tok):
        if ch == "*" and i == len(tok) - 1 and i >= 3:  # præfiks-wildcard: 'klapp*'
            out.append(ch)
        elif ch in _LUCENE_SPECIAL:
            out.append("\\" + ch)
        else:
            out.append(ch)
    return "".join(out)


def _tokens(q: str) -> list[tuple[str, str]]:
    """[(kind, tekst)] hvor kind ∈ {'phrase','op','term'}; tekst er allerede escapet."""
    out: list[tuple[str, str]] = []
    for tok in _TOKEN.findall(q or ""):
        if len(tok) >= 2 and tok.startswith('"') and tok.endswith('"'):
            inner = tok[1:-1].replace("\\", " ").strip()
            if inner:
                out.append(("phrase", f'"{inner}"'))
        elif tok in _OPS:
            out.append(("op", tok))
        else:
            e = _esc_token(tok)
            if re.search(r"[\wæøåÆØÅ]", tok):
                out.append(("term", e))
    # ryd op i operatorer: ingen i start/slut, ingen dobbelte
    cleaned: list[tuple[str, str]] = []
    for kind, t in out:
        if kind == "op":
            if not cleaned or cleaned[-1][0] == "op":
                if cleaned and cleaned[-1][0] == "op":
                    cleaned[-1] = (kind, t)
                continue
        cleaned.append((kind, t))
    while cleaned and cleaned[-1][0] == "op":
        cleaned.pop()
    return cleaned


def lucene_escape(q: str) -> str:
    """Escape Lucene-specialtegn i brugerinput; bevar "citerede fraser" og store AND/OR/NOT."""
    return " ".join(t for _k, t in _tokens(q))


def lucene_queries(q: str) -> list[tuple[str, str]]:
    """Søgestrategi som [(tilstand, lucene)]: brugerens egen syntaks bevares; ellers først AND over
    alle ord (præcision), derefter OR (hvis AND giver 0 hits)."""
    toks = _tokens(q)
    if not toks:
        return []
    if any(k in ("phrase", "op") for k, _ in toks):
        return [("bruger", " ".join(t for _k, t in toks))]
    terms = [t for _k, t in toks]
    if len(terms) == 1:
        return [("enkelt", terms[0])]
    return [("AND", " AND ".join(terms)), ("OR", " OR ".join(terms))]


def _soegeord(q: str) -> list[str]:
    return [w for w in re.findall(r"[\wæøåÆØÅ]{3,}", re.sub(r"\b(AND|OR|NOT)\b", " ", q or ""))]


# ---------------------------------------------------------------------------
# Fælles opslag
# ---------------------------------------------------------------------------

def _kort_by_ids(ids: list[str], **ekstra_pr_id: dict[str, Any]) -> list[dict[str, Any]]:
    """afg_kort for en liste id'er, i samme rækkefølge. ekstra_pr_id: felt -> {id: værdi}."""
    if not ids:
        return []
    rows = db.read(f"MATCH (a:Afgoerelse) WHERE a.id IN $ids RETURN {AFG_KORT_RETURN}", ids=ids)
    by = {r["id"]: r for r in rows}
    out = []
    for i in ids:
        if i in by:
            ekstra = {k: v.get(i) for k, v in ekstra_pr_id.items()}
            out.append(afg_kort(by[i], **ekstra))
    return out


_JNR_RE = re.compile(r"\b(\d{2}/\d{3,6}|[A-ZÆØÅ]{2,5}-\d{1,3}-\d{3,6})\b")
_UUID_RE = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")


def _find_afg(id: str | None, jnr: str | None) -> tuple[str, dict[str, Any]]:
    """Slå afgørelse op via id (uuid/URL) eller jnr. Returnerer (id, ekstra-info)."""
    ekstra: dict[str, Any] = {}
    if id and not jnr and not _UUID_RE.search(str(id)):
        if _JNR_RE.search(str(id)):  # tolerér jnr i id-feltet
            jnr, id = id, None
    if id:
        m = _UUID_RE.search(str(id))
        if not m:
            raise _Hjaelp(f"'{id}' ligner ikke et afgørelses-id (UUID). Brug jnr='23/04985' eller id fra et søgeresultat.")
        rows = db.read("MATCH (a:Afgoerelse {id: $id}) RETURN a.id AS id", id=m.group(0).lower())
        if not rows:
            raise _Hjaelp(f"Ingen afgørelse med id {m.group(0)}.")
        return rows[0]["id"], ekstra
    if jnr:
        m = _JNR_RE.search(str(jnr))
        j = m.group(1) if m else str(jnr).strip()
        rows = db.read(
            "MATCH (a:Afgoerelse) WHERE any(x IN a.jnr WHERE x CONTAINS $j) "
            "RETURN a.id AS id, a.jnr AS jnr, a.dato AS dato, ($j IN a.jnr) AS eksakt "
            "ORDER BY eksakt DESC, a.dato DESC LIMIT 5", j=j)
        if not rows:
            raise _Hjaelp(f"Ingen afgørelse med j.nr. '{jnr}'. Jnr skrives fx '23/04985' (år/løbenummer); "
                          "ældre sager har fx 'NMK-10-01185'. Prøv soeg_afgoerelser(tekst=...) hvis du kun kender emnet.")
        eksakte = [r for r in rows if r["eksakt"]] or rows
        if len(eksakte) > 1:
            ekstra["bemaerkning"] = ("Flere afgørelser har dette j.nr.; viser den nyeste. Øvrige id'er: "
                                     + ", ".join(r["id"] for r in eksakte[1:]))
        return eksakte[0]["id"], ekstra
    raise _Hjaelp("Angiv enten id (UUID) eller jnr (fx '23/04985').")


# ---------------------------------------------------------------------------
# 1. soeg_afgoerelser
# ---------------------------------------------------------------------------

_SOEG_TEKST = f"""
CALL db.index.fulltext.queryNodes('afg_tekst', $q) YIELD node AS a, score
WHERE {FILTER}
WITH a, score ORDER BY score DESC
WITH collect([a, score]) AS rows
WITH size(rows) AS total, rows[0..$limit] AS top
UNWIND top AS r
WITH total, r[0] AS a, r[1] AS score
RETURN total, score, {AFG_KORT_RETURN}
ORDER BY score DESC
"""

_SOEG_FILTRE = f"""
MATCH (a:Afgoerelse) WHERE {FILTER}
WITH a ORDER BY a.dato DESC
WITH collect(a) AS rows
WITH size(rows) AS total, rows[0..$limit] AS top
UNWIND top AS a
RETURN total, null AS score, {AFG_KORT_RETURN}
ORDER BY a.dato DESC
"""

_COUNT_TEKST = f"""
CALL db.index.fulltext.queryNodes('afg_tekst', $q) YIELD node AS a
WHERE {FILTER}
RETURN count(a) AS n
"""

_COUNT_FILTRE = f"MATCH (a:Afgoerelse) WHERE {FILTER} RETURN count(a) AS n"


def _soeg_rader(tekst: str | None, p: dict[str, Any], limit: int) -> tuple[list[dict], str | None]:
    """Kør søgningen; returnerer (rækker, tilstand). Tilstand 'OR' = AND gav 0 hits."""
    if not tekst or not tekst.strip():
        return db.read(_SOEG_FILTRE, limit=limit, **p), None
    forsoeg = lucene_queries(tekst)
    if not forsoeg:
        raise _Hjaelp("Søgeteksten indeholder ingen søgbare ord. Skriv fx tekst='klapning' eller en frase i citationstegn.")
    for tilstand, lq in forsoeg:
        try:
            rows = db.read(_SOEG_TEKST, q=lq, limit=limit, **p)
        except db.QueryError as e:
            raise _Hjaelp(f"Søgeteksten kunne ikke fortolkes som fuldtekstsøgning ({afkort(str(e), 120)}). "
                          "Prøv almindelige ord, evt. med citationstegn om fraser.") from e
        if rows:
            return rows, tilstand
    return [], None


def _diagnose(tekst: str | None, p: dict[str, Any], beskr: dict[str, Any]) -> str:
    """Forklar hvorfor 0 hits: tæl med hvert filter fjernet."""
    dele: list[str] = []
    fnames = {"lovomraade": "lov", "emne": "emne", "udfald": "udfald", "myndighed": "myn", "kommune": "kommune",
              "klagertype": "klager", "fra_dato": "fra", "til_dato": "til"}
    brugt = [k for k in fnames if k in beskr]
    lq = None
    if tekst and tekst.strip():
        f = lucene_queries(tekst)
        lq = f[-1][1] if f else None
    def antal(params):
        if lq:
            return db.read(_COUNT_TEKST, q=lq, **params)[0]["n"]
        return db.read(_COUNT_FILTRE, **params)[0]["n"]
    if lq:
        try:
            ren = antal({k: None for k in p})
            dele.append(f"{ren} afgørelser matcher teksten alene (uden filtre)")
        except db.QueryError:
            pass
    if len(brugt) >= 1 and (lq or len(brugt) > 1):
        for k in brugt:
            pp = dict(p)
            pp[fnames[k]] = None
            try:
                n = antal(pp)
            except db.QueryError:
                continue
            if n:
                dele.append(f"{n} hvis '{k}' udelades")
    if dele:
        return "Ingen afgørelser matcher alle kriterier. " + "; ".join(dele) + ". Fjern eller udvid et filter."
    return ("Ingen afgørelser matcher. Prøv færre/andre søgeord (fx stammen af ordet, synonymer med OR, "
            "'solcelle*' som præfiks) eller færre filtre.")


@_safe
def soeg_afgoerelser(tekst: str | None = None, lovomraade: str | None = None, emne: str | None = None,
                     udfald: str | None = None, myndighed: str | None = None, kommune: str | None = None,
                     fra_dato: str | None = None, til_dato: str | None = None,
                     limit: int = DEFAULT_LIMIT, klagertype: str | None = None) -> dict[str, Any]:
    """Fuldtekst (dansk analyzer) kombineret med graffiltre; uden tekst: nyeste først."""
    limit = _limit(limit)
    p, beskr = _filters(lovomraade, emne, udfald, myndighed, kommune, fra_dato, til_dato, klagertype)
    rows, tilstand = _soeg_rader(tekst, p, limit)
    if not rows:
        return _tom(_diagnose(tekst, p, beskr), filtre=beskr)
    total = rows[0]["total"]
    ekstra: dict[str, list] = {}
    ids = [r["id"] for r in rows]
    if tekst and tekst.strip():
        tekster = {r["id"]: r["t"] for r in db.read(
            "MATCH (a:Afgoerelse) WHERE a.id IN $ids RETURN a.id AS id, a.tekst AS t", ids=ids)}
        ord_ = _soegeord(tekst)
        ekstra["uddrag"] = {i: snippet(tekster.get(i), ord_) for i in ids}
        ekstra["score"] = {r["id"]: round(r["score"], 2) for r in rows}
    res = [afg_kort(r, **{k: v.get(r["id"]) for k, v in ekstra.items()}) for r in rows]
    out: dict[str, Any] = {
        "antal_i_alt": total, "viser": len(res),
        "sorteret_efter": "relevans" if tekst and tekst.strip() else "dato (nyeste først)",
    }
    if beskr:
        out["filtre"] = beskr
    out["resultater"] = res
    noter = []
    if tilstand == "OR":
        noter.append("Ingen afgørelse indeholdt ALLE søgeord; resultaterne indeholder mindst ét af dem "
                     "(sorteret efter relevans). Brug citationstegn eller AND for at kræve alle.")
    if total > len(res):
        noter.append(f"{total - len(res)} flere hits; indsnævr med filtre (lovomraade, emne, udfald, myndighed, "
                     "fra_dato) eller hæv limit (max 50).")
    if noter:
        out["bemaerkning"] = " ".join(noter)
    return out


# ---------------------------------------------------------------------------
# 2. lignende_sager
# ---------------------------------------------------------------------------

@_safe
def lignende_sager(beskrivelse: str, lovomraade: str | None = None, fra_dato: str | None = None,
                   kun_naevnets_vurdering: bool = False, limit: int = DEFAULT_LIMIT,
                   emne: str | None = None, udfald: str | None = None, myndighed: str | None = None,
                   til_dato: str | None = None) -> dict[str, Any]:
    """Semantisk søgning i tekstafsnit (embeddings); aggregeret pr. afgørelse med bedste afsnit som uddrag."""
    if not beskrivelse or not beskrivelse.strip():
        raise _Hjaelp("Beskriv sagen med et par sætninger, fx 'solcelleanlæg 20 ha nær Natura 2000, nabo klager over screening'.")
    limit = _limit(limit)
    p, beskr = _filters(lovomraade, emne, udfald, myndighed, None, fra_dato, til_dato)
    fb_kwargs = {"lovomraade": lovomraade, "emne": emne, "udfald": udfald, "myndighed": myndighed,
                 "fra_dato": fra_dato, "til_dato": til_dato}
    try:
        from ..search.semantic import semantic  # lazy: tung afhængighed (fastembed)
    except Exception as e:  # modul mangler eller model kan ikke indlæses
        return _lignende_fallback(beskrivelse, limit, f"Semantisk søgning er ikke tilgængelig ({type(e).__name__}).", **fb_kwargs)
    n_afsnit = db.read("MATCH (t:Tekstafsnit) RETURN count(t) AS n LIMIT 1")
    if not n_afsnit or not n_afsnit[0]["n"]:
        return _lignende_fallback(
            beskrivelse, limit,
            "Semantisk søgning er ikke tilgængelig: grafen indeholder endnu ingen tekstafsnit med embeddings (kør 'mfkn-graph embed').",
            **fb_kwargs)
    kwargs: dict[str, Any] = {
        "k": limit,
        "fra_dato": p["fra"],
        "sektionstyper": ["naevnets_vurdering"] if kun_naevnets_vurdering else None,
        "driver": db.get_driver(),
    }
    if p["til"]:
        kwargs["til_dato"] = p["til"]
    if p["lov"]:
        kwargs["lovomraader"] = p["lov"]
    if p["emne"]:
        kwargs["emner"] = p["emne"]
    if p["udfald"]:
        kwargs["udfald"] = p["udfald"]
    if p["myn"]:
        kwargs["myndigheder"] = p["myn"]
    try:
        raa = semantic(beskrivelse, **kwargs)
    except Exception as e:
        db.log(f"semantic() fejlede: {type(e).__name__}: {e}")
        return _lignende_fallback(beskrivelse, limit,
                                  f"Semantisk søgning fejlede ({type(e).__name__}: {afkort(str(e), 120)}).", **fb_kwargs)
    if not raa and kun_naevnets_vurdering:
        kwargs["sektionstyper"] = None
        raa = semantic(beskrivelse, **kwargs)
        note0 = "Ingen hits i nævnets vurdering; søgte i alle afsnit."
    else:
        note0 = None
    if not raa:
        return _tom("Ingen lignende sager fundet. Prøv en kortere/anderledes beskrivelse eller fjern filtre.", filtre=beskr)
    raa = raa[:limit]
    ids = [r["afgoerelse_id"] for r in raa]
    uddrag = {}
    for r in raa:
        uddrag[r["afgoerelse_id"]] = [
            {"overskrift": afkort(u.get("overskrift"), 100), "sektionstype": u.get("sektionstype"),
             "tekst": afkort(u.get("tekst"), 420), "score": round(float(u.get("score", 0)), 3)}
            for u in (r.get("uddrag") or [])[:2]]
    score = {r["afgoerelse_id"]: round(float(r["score"]), 3) for r in raa}
    res = _kort_by_ids(ids, score=score, uddrag=uddrag)
    out = {"antal_i_alt": len(res), "viser": len(res), "sorteret_efter": "semantisk lighed",
           "resultater": res}
    if beskr:
        out["filtre"] = beskr
    if note0:
        out["bemaerkning"] = note0
    return out


_FALLBACK_STOP = {"over", "efter", "ikke", "med", "som", "der", "det", "den", "til", "for", "fra", "hvor", "samt",
                  "klage", "klager", "sag", "sagen", "afgørelse", "afgørelsen", "nævnet"}


def _lignende_fallback(beskrivelse: str, limit: int, aarsag: str, *, lovomraade=None, emne=None, udfald=None,
                       myndighed=None, fra_dato=None, til_dato=None) -> dict[str, Any]:
    """Uden embeddings: fuldtekst på beskrivelsens mest karakteristiske ord (AND, så færre ord indtil der er hits,
    til sidst OR) — og sig højt at det er en nødløsning."""
    ord_ = [w for w in dict.fromkeys(w.lower() for w in _soegeord(beskrivelse))
            if len(w) >= 5 and w not in _FALLBACK_STOP]
    ord_ = sorted(ord_, key=len, reverse=True)[:6]
    r: dict[str, Any] = {}
    fkw = {"lovomraade": lovomraade, "emne": emne, "udfald": udfald, "myndighed": myndighed,
           "fra_dato": fra_dato, "til_dato": til_dato, "limit": limit}
    for n in range(len(ord_), 1, -1):
        r = soeg_afgoerelser(tekst=" AND ".join(ord_[:n]), **fkw)
        if r.get("resultater") or "fejl" in r:
            break
    else:
        r = soeg_afgoerelser(tekst=" OR ".join(ord_), **fkw)
    r["bemaerkning"] = (aarsag + " Viser i stedet fuldtekstresultater på ordene " + ", ".join(ord_) +
                        " — mindre præcist end semantisk søgning. " + (r.get("bemaerkning") or "")).strip()
    return r


# ---------------------------------------------------------------------------
# 3. hent_afgoerelse
# ---------------------------------------------------------------------------

_HEAD_NUM = re.compile(r"^\s*(1?\d)\.\s+([A-ZÆØÅ][^\n]{2,110})$")
_HEAD_KENDT = re.compile(
    r"^\s*(Sagens oplysninger|Klagen til [A-ZÆØÅ][\w\- ]+|Klagerne? til [A-ZÆØÅ][\w\- ]+|Klagens indhold|"
    r"(?:Miljø- og Fødevareklagenævnets|Natur- og Miljøklagenævnets|Naturklagenævnets|Miljøklagenævnets) "
    r"(?:bemærkninger(?: og (?:afgørelse|begrundelse))?|afgørelse|prøvelse|vurdering)|"
    r"Nævnets (?:bemærkninger|afgørelse|vurdering)|Den påklagede afgørelse|Indledende bemærkninger|"
    r"Sagens forhistorie|Retsgrundlag|Gebyr)\s*\.?\s*$")


def _sektionstype(overskrift: str | None) -> str:
    o = _norm(overskrift)
    if not o:
        return "afgoerelse"
    if re.search(r"bemærkninger til klagen|høringssvar|udtalelse", o):
        return "bemaerkninger"
    if re.search(r"nævnets? .*?(bemærkninger|afgørelse|vurdering|prøvelse|begrundelse)|nævnets (bemærkninger|afgørelse|vurdering|prøvelse)", o):
        return "naevnets_vurdering"
    if re.search(r"retsgrundlag|lovgrundlag|gældende regler|retlige", o):
        return "retsgrundlag"
    if re.search(r"^klage|klagen|klagerne|klagens|anmodningen", o):
        return "klagen"
    if re.search(r"sagens oplysninger|sagens forhistorie|påklagede afgørelse|natur- og planforhold|sagsfremstilling", o):
        return "sagens_oplysninger"
    if re.search(r"bemærkninger", o):
        return "bemaerkninger"
    return "andet"


def _split_tekst(tekst: str) -> list[dict[str, Any]]:
    """Reserve: del Afgoerelse.tekst i topniveau-sektioner ud fra overskriftslinjer."""
    sektioner: list[dict[str, Any]] = []
    cur = {"overskrift": None, "linjer": []}
    for line in (tekst or "").split("\n"):
        s = line.strip()
        er_overskrift = bool(s) and len(s) < 150 and (
            (_HEAD_NUM.match(s) and not s.endswith(",") and not re.match(r"^\d+\.\s+\d", s)
             and "." not in s[s.find(" "):].rstrip(".")) or _HEAD_KENDT.match(s))
        if er_overskrift:
            if cur["linjer"] or cur["overskrift"]:
                sektioner.append(cur)
            cur = {"overskrift": s.rstrip("."), "linjer": []}
        else:
            cur["linjer"].append(line)
    if cur["linjer"] or cur["overskrift"]:
        sektioner.append(cur)
    out = []
    for s in sektioner:
        txt = "\n".join(s["linjer"]).strip()
        out.append({"overskrift": s["overskrift"], "sektionstype": _sektionstype(s["overskrift"]), "tekst": txt})
    return out


def _sektioner(afg_id: str, med_tekst: bool) -> tuple[list[dict[str, Any]], str]:
    """Sektioner fra Tekstafsnit (hvis de findes) ellers fra Afgoerelse.tekst. -> (sektioner, kilde)."""
    chunks = []
    try:
        chunks = db.read(
            "MATCH (t:Tekstafsnit {afgoerelse_id: $id}) RETURN t.nr AS nr, t.overskrift AS overskrift, "
            "t.sektionstype AS sektionstype, t.tekst AS tekst ORDER BY t.nr", id=afg_id)
    except db.QueryError:
        chunks = []
    if chunks:
        sekt: list[dict[str, Any]] = []
        for c in chunks:
            key = (c["overskrift"], c["sektionstype"])
            if sekt and (sekt[-1]["overskrift"], sekt[-1]["sektionstype"]) == key:
                seen = sekt[-1]["_seen"]
                for para in re.split(r"\n\s*\n", c["tekst"] or ""):
                    if para.strip() and para.strip() not in seen:
                        seen.add(para.strip())
                        sekt[-1]["_paras"].append(para.strip())
            else:
                paras = [x.strip() for x in re.split(r"\n\s*\n", c["tekst"] or "") if x.strip()]
                sekt.append({"overskrift": c["overskrift"], "sektionstype": c["sektionstype"],
                             "_paras": paras, "_seen": set(paras)})
        for s in sekt:
            s["tekst"] = "\n\n".join(s.pop("_paras"))
            s.pop("_seen")
        return sekt, "tekstafsnit"
    rows = db.read("MATCH (a:Afgoerelse {id: $id}) RETURN a.tekst AS t", id=afg_id)
    return _split_tekst(rows[0]["t"] if rows else ""), "afgoerelse.tekst"


_AFSNIT_ALIAS = {
    "naevnets_vurdering": "naevnets_vurdering", "nævnets vurdering": "naevnets_vurdering",
    "nævnets bemærkninger": "naevnets_vurdering", "nævnets begrundelse": "naevnets_vurdering",
    "begrundelse": "naevnets_vurdering", "vurdering": "naevnets_vurdering",
    "nævnets bemærkninger og afgørelse": "naevnets_vurdering", "afgørelse": None,
    "klagen": "klagen", "klage": "klagen", "sagens_oplysninger": "sagens_oplysninger",
    "sagens oplysninger": "sagens_oplysninger", "bemaerkninger": "bemaerkninger",
    "retsgrundlag": "retsgrundlag", "andet": "andet",
}


def _vaelg_afsnit(sektioner: list[dict[str, Any]], afsnit: str) -> list[dict[str, Any]]:
    typer = {s["sektionstype"] for s in sektioner}
    a = _norm(afsnit)
    kandidat = _AFSNIT_ALIAS.get(a, a.replace(" ", "_"))
    if kandidat in typer:
        valgt = [s for s in sektioner if s["sektionstype"] == kandidat]
    else:
        valgt = [s for s in sektioner if a and a in _norm(s["overskrift"])]
    return valgt


def _fmt_hjemmel(h: dict[str, Any]) -> str:
    s = h["bestemmelse"]
    stk = h.get("stk")
    if stk:
        s += ", stk. " + (", ".join(str(x) for x in stk) if isinstance(stk, (list, tuple)) else str(stk))
    nr = h.get("nr")
    if nr:
        s += ", nr. " + (", ".join(str(x) for x in nr) if isinstance(nr, (list, tuple)) else str(nr))
    return s


@_safe
def hent_afgoerelse(id: str | None = None, jnr: str | None = None, med_tekst: bool = False,
                    afsnit: str | None = None, max_tegn: int = 9000) -> dict[str, Any]:
    """Fuld metadata for én afgørelse; evt. hele teksten (`med_tekst`) eller kun ét afsnit (`afsnit`)."""
    afg_id, ekstra = _find_afg(id, jnr)
    max_tegn = max(1000, min(int(max_tegn or 9000), 80000))
    base = db.read(f"""
        MATCH (a:Afgoerelse {{id: $id}})
        RETURN {AFG_KORT_RETURN},
          a.udsteder AS udsteder, a.udsteder_kode AS udsteder_kode, a.resume AS resume,
          a.er_naevnsafgoerelse AS er_naevnsafgoerelse, a.indbragt_for_domstol AS indbragt_for_domstol,
          a.er_principafgoerelse AS er_principafgoerelse, a.klagegebyr_tilbagebetales AS klagegebyr_tilbagebetales,
          a.afgjort_af AS afgjort_af, a.har_bilag AS har_bilag,
          size(a.tekst) AS tekst_tegn,
          [(a)-[r:HAR_HJEMMEL]->(b:Bestemmelse) | {{bestemmelse: b.label, stk: r.stk, nr: r.nr}}] AS hjemmel,
          [(a)-[r:HENVISER_TIL]->(b:Bestemmelse) | {{b: b.label, antal: r.antal}}] AS henviser_til,
          [(a)-[:HENVISER_TIL_RETSAKT]->(x:Retsakt)
           WHERE NOT EXISTS {{ (a)-[:HAR_HJEMMEL|HENVISER_TIL]->(:Bestemmelse)-[:DEL_AF]->(x) }} | x.navn] AS retsakter,
          [(a)-[r:PAAKLAGET_AFGOERELSE_FRA]->(m:Myndighed) | {{myndighed: m.navn, dato: r.dato, emne: r.emne, antal: r.antal}}] AS paaklagede,
          [(a)-[:HAR_EMNE]->(e:Emne) | e.navn] AS emner,
          [(a)-[:VEDROERER_OMRAADE]->(o:Omraade) | {{type: o.type, nr: o.nr, navn: o.navn}}] AS omraader,
          [(a)-[:I_KOMMUNE]->(k:Kommune) | k.navn] AS kommuner,
          [(a)-[r:CITERER_DOM]->(d:Dom) | {{sagsnr: d.sagsnr, navn: d.navn, domstol: d.domstol, praemis: r.praemis}}] AS domme,
          [(a)-[:ANVENDER_UDGAVE]->(x:RetsaktUdgave) | {{nr: x.key, titel: x.titel}}] AS udgaver
        """, id=afg_id)[0]
    out = afg_kort(base)
    for k in ("udsteder", "udsteder_kode", "afgjort_af", "er_naevnsafgoerelse", "indbragt_for_domstol",
              "er_principafgoerelse", "klagegebyr_tilbagebetales"):
        if base.get(k) is not None:
            out[k] = base[k]
    if base.get("har_bilag"):
        out["har_bilag"] = True
    if base.get("resume"):
        out["resume"] = afkort(base["resume"], 600)
    slim = bool(afsnit or med_tekst)  # når tekst er bedt om: hold metadata kort, så svaret ikke bliver for stort
    out["hjemmel"] = list(dict.fromkeys(_fmt_hjemmel(h) for h in base["hjemmel"]))
    hv = sorted({h["b"]: h["antal"] or 0 for h in base["henviser_til"]}.items(), key=lambda x: -x[1])
    if not slim:
        out["henviser_til"] = [f"{b} ({n}x)" if n and n > 1 else b for b, n in hv[:15]]
        if len(hv) > 15:
            out["henviser_til"].append(f"… +{len(hv) - 15} flere")
        out["retsakter_uden_paragraf"] = base["retsakter"][:10]
    out["paaklagede"] = [
        {k: (afkort(v, 160) if k == "emne" else v) for k, v in p.items()
         if v is not None and not (k == "antal" and v == 1)}
        for p in base["paaklagede"]][:6]
    out["emner"] = base["emner"]
    out["omraader"] = [{k: v for k, v in o.items() if v} for o in base["omraader"]][: 6 if slim else 12]
    out["kommuner"] = base["kommuner"]
    out["domme"] = [{k: v for k, v in d.items() if v} for d in base["domme"]][: 6 if slim else 12]
    if not slim:
        out["udgaver"] = [f"{u['nr']}: {u['titel']}" if u.get("titel") else u["nr"] for u in base["udgaver"]][:8]
    # citationer (afgørelser der citerer / citeres)
    for navn, mønster in (("citerer", "(a)-[:CITERER_AFGOERELSE]->(b:Afgoerelse)"),
                          ("citeres_af", "(a)<-[:CITERER_AFGOERELSE]-(b:Afgoerelse)")):
        rows = db.read(f"""MATCH (x:Afgoerelse {{id: $id}}) MATCH {mønster.replace('(a)', '(x)')}
                           WITH DISTINCT b ORDER BY b.dato DESC
                           WITH collect(b) AS bs
                           RETURN size(bs) AS antal, [a IN bs[0..6] | a.id] AS ids""", id=afg_id)
        antal = rows[0]["antal"] if rows else 0
        out[navn] = {"antal": antal} if slim else {
            "antal": antal, "afgoerelser": _kort_by_ids(rows[0]["ids"]) if antal else []}
    uloest = db.read("MATCH (a:Afgoerelse {id: $id})-[r:CITERER_AFGOERELSE]->(x:ReferenceAfgoerelse) "
                     "RETURN count(x) AS n", id=afg_id)
    if uloest and uloest[0]["n"]:
        out["citerer"]["uloeste_henvisninger"] = uloest[0]["n"]
    analyse = _analyse_for(afg_id, slim)
    if analyse:
        out["analyse"] = analyse
    # sektioner / tekst
    sekt, kilde = _sektioner(afg_id, med_tekst=True)
    out["sektioner"] = [{"overskrift": afkort(s["overskrift"], 90), "sektionstype": s["sektionstype"],
                         "tegn": len(s["tekst"] or "")} for s in sekt]
    out["tekst_tegn"] = base["tekst_tegn"]
    noter = [ekstra["bemaerkning"]] if ekstra.get("bemaerkning") else []
    if afsnit:
        valgt = _vaelg_afsnit(sekt, afsnit)
        if not valgt and _norm(afsnit) in _AFSNIT_ALIAS and len(sekt) <= 2:
            valgt = sekt  # ældre afgørelser uden overskrifter: hele teksten er afgørelsen
            noter.append(f"Afgørelsen har ingen afsnitsopdeling; viser hele teksten i stedet for '{afsnit}'.")
        if not valgt:
            noter.append(f"Intet afsnit matcher '{afsnit}'. Tilgængelige afsnit: "
                         + "; ".join(f"{s['sektionstype']} ('{s['overskrift']}')" for s in out["sektioner"])
                         + ". Brug en sektionstype (fx 'naevnets_vurdering') eller del af en overskrift.")
        else:
            out["afsnit"], afkortet = _begraens(valgt, max_tegn)
            if afkortet:
                noter.append(f"Teksten er afkortet til {max_tegn} tegn; hent resten med hæv max_tegn.")
    elif med_tekst:
        out["afsnit"], afkortet = _begraens(sekt, max_tegn)
        if afkortet:
            noter.append(f"Teksten er afkortet til {max_tegn} tegn (af {base['tekst_tegn']}); "
                         "brug afsnit='naevnets_vurdering' for begrundelsen eller hæv max_tegn.")
    else:
        noter.append("Selve teksten er ikke hentet. Brug afsnit='naevnets_vurdering' for nævnets begrundelse "
                     "eller med_tekst=true.")
    if noter:
        out["bemaerkning"] = " ".join(noter)
    return out


_ANALYSE = """
MATCH (a:Afgoerelse {id: $id}) WHERE a.analyse_resume IS NOT NULL
RETURN a.analyse_resume AS resume, a.analyse_udfald AS udfald, a.projekttype AS projekttype, a.klagertyper AS klagertyper,
  a.praksisaendring AS praksisaendring, a.praksisaendring_begrundelse AS praksisaendring_begrundelse,
  a.analyse_model AS model, a.analyse_version AS version,
  [(r:Retsspoergsmaal)-[:I_AFGOERELSE]->(a) | {id: r.id, spoergsmaal: r.spoergsmaal, svar: r.svar, type: r.type,
      vaegt: r.vaegt, praksisudsagn: r.praksisudsagn, afgoerende_fakta: r.afgoerende_fakta, citat: r.citat,
      citat_verificeret: r.citat_verificeret, bestemmelser: [(r)-[:VEDROERER]->(b:Bestemmelse) | b.label],
      bestemmelser_tekst: r.bestemmelser_tekst,
      dokumenteret_i: [(r)-[:DOKUMENTERET_I]->(t:Tekstafsnit) | coalesce(t.overskrift, t.sektionstype)]}] AS retsspoergsmaal
"""

ANALYSE_NOTE = ("Analysen er maskinlavet (LLM) og kontrolleret automatisk: citat_verificeret=true betyder blot at "
                "citatet findes ordret i afgørelsen. Læs afgørelsens tekst (afsnit='naevnets_vurdering') før juridisk brug.")


def _analyse_for(afg_id: str, slim: bool) -> dict[str, Any] | None:
    """Maskinlavet analyse (resumé, retsspørgsmål, citater) hvis `mfkn-graph load-praksis` er kørt for afgørelsen."""
    rows = db.read(_ANALYSE, id=afg_id)
    if not rows:
        return None
    r = rows[0]
    rs = sorted(r["retsspoergsmaal"], key=lambda x: int(x["id"].rsplit("rs", 1)[-1]) if "rs" in x["id"] else 0)
    ud = []
    for x in rs:
        d = {"id": x["id"], "spoergsmaal": x["spoergsmaal"], "svar": x["svar"], "type": x["type"], "vaegt": x["vaegt"],
             "praksisudsagn": x["praksisudsagn"], "bestemmelser": x["bestemmelser"] or x.get("bestemmelser_tekst") or []}
        if not slim:
            d["afgoerende_fakta"] = x["afgoerende_fakta"]
            d["citat"] = x["citat"]
            dok = list(dict.fromkeys(s for s in (x.get("dokumenteret_i") or []) if s))
            if dok:
                d["dokumenteret_i"] = dok
        d["citat_verificeret"] = x["citat_verificeret"]
        ud.append(d)
    out = {"resume": r["resume"], "projekttype": r["projekttype"], "klagertyper": r["klagertyper"],
           "retsspoergsmaal": ud, "model": r["model"], "bemaerkning": ANALYSE_NOTE}
    if r.get("udfald"):
        out["udfald"] = r["udfald"]
    if r["praksisaendring"]:
        out["praksisaendring"] = r["praksisaendring_begrundelse"] or True
    return out


def _begraens(sektioner: list[dict[str, Any]], max_tegn: int) -> tuple[list[dict[str, Any]], bool]:
    brugt, afkortet, ud = 0, False, []
    for s in sektioner:
        t = s["tekst"] or ""
        rest = max_tegn - brugt
        if rest <= 0:
            afkortet = True
            break
        if len(t) > rest:
            t = t[:rest].rsplit(" ", 1)[0] + " […afkortet]"
            afkortet = True
        ud.append({"overskrift": s["overskrift"], "sektionstype": s["sektionstype"], "tekst": t})
        brugt += len(t)
    return ud, afkortet


# ---------------------------------------------------------------------------
# 4. praksis_for_bestemmelse
# ---------------------------------------------------------------------------

from ..extract.law_vocab import KORT_ALIAS as RETSAKT_ALIAS  # noqa: E402
_STOP = {"i", "af", "jf", "efter", "og", "samt", "eller", "lov", "loven", "lovens", "bekendtgørelse", "bek",
         "stk", "nr", "litra", "den", "det", "til", "for", "om", "paragraf", "artikel", "art", "pkt",
         "bilag", "kap", "kapitel", "dagældende", "tidligere", "nugældende"}
_PARA = re.compile(r"(?:§+|paragraf)\s*(\d{1,4})\s?([a-h])?(?![\wæøå])", re.I)
_PARA_MORE = re.compile(r"\s*(?:,|og|samt|eller)\s+(\d{1,4})\s?([a-h])?(?![\wæøå])(?!\.?\s*(?:pkt|stk))", re.I)
_ART = re.compile(r"(?:artikel|art\.?)\s*(\d{1,3})\s?([a-z])?(?![\wæøå])", re.I)
_BILAG = re.compile(r"\bbilag\s+(\d{1,3}|[IVX]{1,4})\s?([a-d])?(?![\wæøå])", re.I)
_KAP = re.compile(r"\b(?:kapitel|kap\.?)\s*(\d{1,3})\s?([a-d])?(?![\wæøå])", re.I)


def parse_bestemmelse(tekst: str) -> dict[str, Any]:
    """Fritekst ('mbl § 24 a', '§ 33 i miljøbeskyttelsesloven', 'habitatdirektivet artikel 6',
    'miljøvurderingsloven bilag 6', 'mbl kapitel 5') ->
    {retsakt_key|None, paragraffer: ['24 a'], artikel: bool, rest}. Rent tekstarbejde, ingen DB."""
    t = (tekst or "").strip()
    paragraffer: list[str] = []
    artikel = False
    rest = t
    m = _PARA.search(t)
    if m:
        paragraffer.append(m.group(1) + (f" {m.group(2).lower()}" if m.group(2) else ""))
        pos = m.end()
        while True:
            m2 = _PARA_MORE.match(t, pos)
            if not m2:
                break
            paragraffer.append(m2.group(1) + (f" {m2.group(2).lower()}" if m2.group(2) else ""))
            pos = m2.end()
        rest = t[: m.start()] + " " + t[pos:]
    elif (ma := _ART.search(t)):
        artikel = True
        paragraffer.append("art. " + ma.group(1) + (f" {ma.group(2).lower()}" if ma.group(2) else ""))
        rest = t[: ma.start()] + " " + t[ma.end():]
    elif (mb := _BILAG.search(t)):
        nr = mb.group(1).upper() if not mb.group(1).isdigit() else mb.group(1)
        paragraffer.append("bilag " + nr + (f" {mb.group(2).lower()}" if mb.group(2) else ""))
        rest = t[: mb.start()] + " " + t[mb.end():]
    elif (mk := _KAP.search(t)):
        paragraffer.append("kap. " + mk.group(1) + (f" {mk.group(2).lower()}" if mk.group(2) else ""))
        rest = t[: mk.start()] + " " + t[mk.end():]
    rest = re.sub(r"\b(?:stk|nr|litra|pkt)\.?\s*\d+\w*", " ", rest, flags=re.I)
    rest = re.sub(r"[§,;()]", " ", rest)
    rk = _find_retsakt(rest)
    return {"retsakt_key": rk, "paragraffer": paragraffer, "artikel": artikel, "rest": rest.strip()}


def _find_retsakt(rest: str) -> str | None:
    rest = rest.strip()
    if not rest:
        return None
    m = re.search(r"\d{2,4}/\d{1,4}", rest)
    if m:
        n = normalize_retsakt(("direktiv " if "forordning" not in rest.lower() else "forordning ") + m.group(0))
        if n:
            return n[0]
    words = re.findall(r"[\wæøåÆØÅ][\wæøåÆØÅ\-]*", rest)
    for w in words:
        if w.lower() in RETSAKT_ALIAS:
            return RETSAKT_ALIAS[w.lower()]
    # 'lov om ...' / 'bekendtgørelse [nr. X] [af Y] om ...' (bemærk: 'nr. X' kan være fjernet i parse_bestemmelse)
    mm = re.search(
        r"(?i)\b(?:lov(?:bekendtgørelse)?|bekendtgørelse)"
        r"(?:\s+(?:nr\.?\s*)?\d+)?(?:\s+af\s+\d{1,2}\.?\s+[a-zæøå]+\s+\d{4})?\s+om\s+.+",
        rest,
    )
    if mm:
        # Prøv både hele frasen og ren 'lov/bekendtgørelse om <titel>' uden nr./dato
        for cand in (mm.group(0), re.sub(r"(?i)\b(lov(?:bekendtgørelse)?|bekendtgørelse)\s+.*?\s+om\s+", r"\1 om ", mm.group(0), count=1)):
            n = normalize_retsakt(cand)
            if n:
                return n[0]
    for w in words:
        if w.lower() in _STOP:
            continue
        n = normalize_retsakt(w)
        if n:
            return n[0]
    return None


@_ttl_cache()
def _retsakt_cache() -> list[dict[str, Any]]:
    return db.read("MATCH (b:Bestemmelse)<-[r:HAR_HJEMMEL|HENVISER_TIL]-(a:Afgoerelse) "
                   "RETURN b.retsakt_key AS key, count(DISTINCT a) AS antal ORDER BY antal DESC")


def _bestemmelse_keys(tekst: str) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Løs fritekst til eksisterende Bestemmelse-noder; ellers _Hjaelp med forslag."""
    parsed = parse_bestemmelse(tekst)
    rk, paras = parsed["retsakt_key"], parsed["paragraffer"]
    if not paras:
        if rk:
            top = db.read("MATCH (b:Bestemmelse {retsakt_key: $rk})<-[:HAR_HJEMMEL|HENVISER_TIL]-(a:Afgoerelse) "
                          "RETURN b.label AS label, count(DISTINCT a) AS n ORDER BY n DESC LIMIT 10", rk=rk)
            raise _Hjaelp(
                f"Angiv også en paragraf/artikel for '{rk}', fx '{rk} § 5'. Mest anvendte bestemmelser: "
                + "; ".join(f"{t['label']} ({t['n']})" for t in top) + ".")
        raise _Hjaelp(f"Kunne ikke finde en paragraf i '{tekst}'. Skriv fx 'mbl § 24 a', 'miljøvurderingsloven § 21', "
                      "'miljøvurderingsloven bilag 6' eller 'habitatdirektivet artikel 6'.")
    if not rk:
        # Kun paragraf: vis hvilke retsakter der har den
        rows = db.read("MATCH (b:Bestemmelse) WHERE b.paragraf IN $p "
                       "OPTIONAL MATCH (b)<-[:HAR_HJEMMEL|HENVISER_TIL]-(a:Afgoerelse) "
                       "RETURN b.label AS label, count(DISTINCT a) AS n ORDER BY n DESC LIMIT 8", p=paras)
        raise _Hjaelp(
            f"Hvilken lov/retsakt gælder '{tekst}'? Angiv fx 'mbl § {paras[0]}'. Bestemmelser med dette nummer i grafen: "
            + "; ".join(f"{r['label']} ({r['n']})" for r in rows) + ".")
    keys = [bestemmelse_key(rk, p) for p in paras]
    rows = db.read("MATCH (b:Bestemmelse) WHERE b.key IN $keys RETURN b.key AS key, b.label AS label", keys=keys)
    if rows:
        return rows, parsed
    # findes ikke: foreslå nærliggende
    m_tal = re.match(r"(?:art\. |bilag |kap\. )?(\d+|[IVX]+)", paras[0], re.I)
    tal = m_tal.group(1) if m_tal else paras[0]
    like = db.read("MATCH (b:Bestemmelse {retsakt_key: $rk}) "
                   "WHERE b.paragraf STARTS WITH $t OR b.paragraf STARTS WITH 'art. '+$t "
                   "   OR b.paragraf STARTS WITH 'bilag '+$t OR b.paragraf STARTS WITH 'kap. '+$t "
                   "OPTIONAL MATCH (b)<-[:HAR_HJEMMEL|HENVISER_TIL]-(a:Afgoerelse) "
                   "RETURN b.label AS label, count(DISTINCT a) AS n ORDER BY n DESC LIMIT 6", rk=rk, t=tal)
    if like:
        raise _Hjaelp(f"Bestemmelsen '{keys[0]}' findes ikke i grafen (ingen afgørelse henviser til den). "
                      "Lignende: " + "; ".join(f"{r['label']} ({r['n']})" for r in like) + ".")
    ret = [r for r in _retsakt_cache() if r["key"] == rk]
    if ret:
        top = db.read("MATCH (b:Bestemmelse {retsakt_key: $rk})<-[:HAR_HJEMMEL|HENVISER_TIL]-(a:Afgoerelse) "
                      "RETURN b.label AS label, count(DISTINCT a) AS n ORDER BY n DESC LIMIT 8", rk=rk)
        raise _Hjaelp(f"Bestemmelsen '{keys[0]}' findes ikke i grafen. Mest anvendte for {rk}: "
                      + "; ".join(f"{r['label']} ({r['n']})" for r in top) + ".")
    raise _Hjaelp(f"Retsakten '{rk}' (fra '{tekst}') forekommer ikke i grafen. Se vokabular('retsakter') for de retsakter, "
                  "der er brugt i afgørelserne.")


_PRAKSIS_ROWS = {
    False: f"""
        MATCH (a:Afgoerelse)-[r:HAR_HJEMMEL|HENVISER_TIL]->(b:Bestemmelse)
        WHERE b.key IN $keys AND {FILTER}
        WITH a, any(t IN collect(type(r)) WHERE t = 'HAR_HJEMMEL') AS hjemmel
        RETURN a.id AS id, a.aar AS aar, a.dato AS dato, hjemmel,
               [(a)-[:HAR_UDFALD]->(u:Udfald) | u.navn] AS udfald,
               count{{ (a)<-[:CITERER_AFGOERELSE]-(:Afgoerelse) }} AS citeret""",
    True: f"""
        MATCH (a:Afgoerelse)-[r:HAR_HJEMMEL]->(b:Bestemmelse)
        WHERE b.key IN $keys AND {FILTER}
        WITH DISTINCT a, true AS hjemmel
        RETURN a.id AS id, a.aar AS aar, a.dato AS dato, hjemmel,
               [(a)-[:HAR_UDFALD]->(u:Udfald) | u.navn] AS udfald,
               count{{ (a)<-[:CITERER_AFGOERELSE]-(:Afgoerelse) }} AS citeret""",
}


def _medhold_andel(rows: list[dict[str, Any]], flag: dict[str, bool | None]) -> dict[str, Any]:
    afgjorte = medhold = 0
    for r in rows:
        fl = [flag.get(u) for u in r["udfald"] if flag.get(u) is not None]
        if fl:
            afgjorte += 1
            medhold += any(fl)
    return {"afgjorte": afgjorte, "medhold_for_klager": medhold,
            "medhold_for_klager_andel_pct": round(100 * medhold / afgjorte, 1) if afgjorte else None}


def _afloest_note(retsakt_key: str | None) -> str | None:
    if not retsakt_key:
        return None
    rows = db.read(
        "MATCH (r:Retsakt {key: $rk}) "
        "OPTIONAL MATCH (r)-[a1:AFLOEST_AF]->(ny:Retsakt) "
        "OPTIONAL MATCH (gl:Retsakt)-[a2:AFLOEST_AF]->(r) "
        "RETURN collect(DISTINCT CASE WHEN ny IS NULL THEN null ELSE {navn: ny.navn, key: ny.key, aar: a1.aar} END) AS ny, "
        "       collect(DISTINCT CASE WHEN gl IS NULL THEN null ELSE {navn: gl.navn, key: gl.key, aar: a2.aar} END) AS gl",
        rk=retsakt_key,
    )
    if not rows:
        return None
    dele: list[str] = []
    for x in rows[0].get("ny") or []:
        if x:
            aar = f" ({x['aar']})" if x.get("aar") else ""
            dele.append(f"Retsakten blev afløst af {x['navn']}{aar} — søg evt. også der for nyere praksis.")
    for x in rows[0].get("gl") or []:
        if x:
            aar = f" ({x['aar']})" if x.get("aar") else ""
            dele.append(f"Retsakten afløste {x['navn']}{aar} — søg evt. også der for ældre praksis.")
    return " ".join(dele) if dele else None


@_safe
def praksis_for_bestemmelse(bestemmelse: str, som_hjemmel: bool = False, fra_dato: str | None = None,
                            limit: int = DEFAULT_LIMIT, til_dato: str | None = None, emne: str | None = None,
                            myndighed: str | None = None) -> dict[str, Any]:
    """Antal pr. år, udfaldsfordeling og nyeste/mest citerede afgørelser for en lovbestemmelse."""
    limit = _limit(limit)
    best, parsed = _bestemmelse_keys(bestemmelse)
    p, beskr = _filters(None, emne, None, myndighed, None, fra_dato, til_dato)
    rows = db.read(_PRAKSIS_ROWS[bool(som_hjemmel)], keys=[b["key"] for b in best], **p)
    label = ", ".join(b["label"] for b in best)
    if not rows:
        return _tom(f"Ingen afgørelser {'med' if som_hjemmel else 'der henviser til eller har'} {label} som hjemmel "
                    "matcher filtrene. Prøv uden fra_dato/emne/myndighed" + ("" if som_hjemmel else "") + ".",
                    bestemmelse=label, filtre=beskr)
    flag = {r["navn"]: r["medhold_for_klager"] for r in _vocab()["udfald"]}
    pr_aar = Counter(r["aar"] for r in rows if r["aar"])
    udf = Counter(u for r in rows for u in r["udfald"])
    nyeste_ids = [r["id"] for r in sorted(rows, key=lambda r: r["dato"] or "", reverse=True)[:limit]]
    cit = sorted((r for r in rows if r["citeret"]), key=lambda r: (-r["citeret"], r["dato"] or ""))[: min(limit, 8)]
    citmap = {r["id"]: r["citeret"] for r in cit}
    out: dict[str, Any] = {
        "bestemmelse": label,
        "antal_afgoerelser": len(rows),
        "antal_som_hjemmel": sum(1 for r in rows if r["hjemmel"]),
        "antal_pr_aar": {str(y): n for y, n in sorted(pr_aar.items())},
        "udfald": dict(udf.most_common()),
        **_medhold_andel(rows, flag),
    }
    if beskr:
        out["filtre"] = beskr
    out["nyeste"] = _kort_by_ids(nyeste_ids)
    out["mest_citerede"] = _kort_by_ids([r["id"] for r in cit], citeret_af=citmap)
    noter = ["'antal_afgoerelser' omfatter afgørelser der henviser til bestemmelsen i teksten"
             + ("" if som_hjemmel else " (sæt som_hjemmel=true for kun dem hvor den er afgørelsens hjemmel)") + "."]
    if len(parsed["paragraffer"]) > 1:
        noter.append("Flere paragraffer blev slået sammen.")
    afl = _afloest_note(parsed.get("retsakt_key"))
    if afl:
        noter.append(afl)
    out["bemaerkning"] = " ".join(noter)
    return out


# ---------------------------------------------------------------------------
# 5. relaterede_afgoerelser
# ---------------------------------------------------------------------------

_DELER = f"""
MATCH (x0:Afgoerelse {{id: $id}})-[r1:HAR_HJEMMEL|HAR_EMNE|VEDROERER_OMRAADE|CITERER_DOM]->(x)
      <-[r2:HAR_HJEMMEL|HAR_EMNE|VEDROERER_OMRAADE|CITERER_DOM]-(a:Afgoerelse)
WHERE a <> x0 AND type(r1) = type(r2)
WITH a, x, type(r1) AS t, count{{ (x)<--() }} AS deg
WITH a, collect({{t: t, n: coalesce(x.label, x.navn, x.sagsnr, x.key),
    w: CASE t WHEN 'VEDROERER_OMRAADE' THEN 4.0 WHEN 'HAR_HJEMMEL' THEN 3.0 WHEN 'CITERER_DOM' THEN 2.0 ELSE 1.0 END
       / log(deg + 1.0)}}) AS fx
WITH a, fx, reduce(s = 0.0, f IN fx | s + f.w) AS score
ORDER BY score DESC, a.dato DESC LIMIT $limit
RETURN {AFG_KORT_RETURN}, score, fx
"""


@_safe
def relaterede_afgoerelser(id: str | None = None, jnr: str | None = None, limit: int = 6) -> dict[str, Any]:
    """Citerer / citeres af / deler hjemmel, emne, område eller dom (top-n efter vægtet overlap)."""
    limit = _limit(limit)
    afg_id, ekstra = _find_afg(id, jnr)
    out: dict[str, Any] = {"udgangspunkt": _kort_by_ids([afg_id])[0]}
    for navn, mønster in (("citerer", "(x)-[:CITERER_AFGOERELSE]->(b:Afgoerelse)"),
                          ("citeres_af", "(x)<-[:CITERER_AFGOERELSE]-(b:Afgoerelse)")):
        rows = db.read(f"""MATCH (x:Afgoerelse {{id: $id}}) MATCH {mønster}
                           WITH DISTINCT b ORDER BY b.dato DESC
                           WITH collect(b) AS bs
                           RETURN size(bs) AS antal, [a IN bs[0..$limit] | a.id] AS ids""", id=afg_id, limit=limit)
        antal = rows[0]["antal"] if rows else 0
        out[navn] = {"antal": antal, "afgoerelser": _kort_by_ids(rows[0]["ids"]) if antal else []}
    deler = db.read(_DELER, id=afg_id, limit=limit)
    res = []
    for r in deler:
        fx = sorted(r["fx"], key=lambda f: -f["w"])
        faelles = list(dict.fromkeys(f["n"] for f in fx))[:5]
        res.append(afg_kort(r, score=round(r["score"], 2), faelles=faelles))
    out["deler_hjemmel_emne_omraade"] = res
    if not (out["citerer"]["antal"] or out["citeres_af"]["antal"] or res):
        out["bemaerkning"] = "Ingen relaterede afgørelser fundet i grafen."
    else:
        out["bemaerkning"] = ("'deler_...' er rangeret efter vægtet overlap (sjældne fælles noder — områder, "
                              "hjemmelsparagraffer, EU-domme — vægter tungere end almindelige emner); "
                              "'faelles' viser hvad der deles.")
    if ekstra.get("bemaerkning"):
        out["bemaerkning"] += " " + ekstra["bemaerkning"]
    return out


# ---------------------------------------------------------------------------
# 6. praksis_for_omraade
# ---------------------------------------------------------------------------

def parse_omraade(tekst: str) -> dict[str, Any]:
    """'Natura 2000 nr. 162' -> {type:'natura2000', nr:'162'}; 'H143' -> habitatomraade; navn -> navn."""
    t = (tekst or "").strip()
    low = t.lower()
    m = re.search(r"(?<![\wæøå])([hf])\s?-?(\d{1,3})(?![\wæøå\d])", low)
    if m and not re.search(r"natura|vandomr|vandområde|ramsar", low[: m.start()]):
        typ = "habitatomraade" if m.group(1) == "h" else "fuglebeskyttelsesomraade"
        return {"type": typ, "nr": m.group(1).upper() + m.group(2), "navn": None}
    m = re.search(r"\b(\d{1,3})\b", low)
    typ = None
    if re.search(r"natura", low):
        typ = "natura2000"
        m = re.search(r"(?:nr\.?\s*|område\s*|omr\.?\s*)?(?<![\d])(?!2000\b)(\d{1,3})\b", re.sub(r"natura\s*-?\s*2000", " ", low))
    elif re.search(r"vandomr|vandområde", low):
        typ = "vandomraade"
    elif re.search(r"ramsar", low):
        typ = "ramsar"
    elif re.search(r"fuglebesk|\bsps\b", low):
        typ = "fuglebeskyttelsesomraade"
    elif re.search(r"habitat", low):
        typ = "habitatomraade"
    nr_m = m
    nr = nr_m.group(1) if nr_m else None
    navn = None
    if nr is None or not re.fullmatch(r"(?:\D{0,25})?\d{1,3}\D{0,8}", low):
        navn_txt = re.sub(r"natura\s*-?\s*2000|vandområde|vandomr\w*|ramsar|fuglebeskyttelsesområde\w*|habitatområde\w*|\bnr\.?|\d+", " ", low)
        navn_txt = re.sub(r"\s+", " ", navn_txt).strip()
        navn = navn_txt or None
        if nr is not None and navn:  # nummer + navn: brug nummeret
            navn = None
    if nr is None and navn is None and typ is None:
        navn = low or None
    return {"type": typ, "nr": nr, "navn": navn}


_OMRAADE_AFG = f"""
MATCH (a:Afgoerelse)-[v:VEDROERER_OMRAADE]->(o:Omraade)
WHERE (o.key IN $keys OR EXISTS {{ (o)-[:DEL_AF_OMRAADE]->(p:Omraade) WHERE p.key IN $keys }})
  AND ($fra IS NULL OR a.dato >= date($fra)) AND ($til IS NULL OR a.dato <= date($til))
WITH a, collect(DISTINCT o.nr) AS onrs, head(collect(v.uddrag)) AS uddrag
WITH a, onrs, uddrag ORDER BY a.dato DESC
WITH collect([a, onrs, uddrag]) AS rows
WITH size(rows) AS total, rows[0..$limit] AS top
UNWIND top AS r
WITH total, r[0] AS a, r[1] AS onrs, r[2] AS uddrag
RETURN total, onrs, uddrag, {AFG_KORT_RETURN}
ORDER BY a.dato DESC
"""


@_safe
def praksis_for_omraade(omraade: str, limit: int = DEFAULT_LIMIT, fra_dato: str | None = None,
                        til_dato: str | None = None) -> dict[str, Any]:
    """Afgørelser der vedrører et Natura 2000-/habitat-/fuglebeskyttelses-/Ramsar-/vandområde."""
    limit = _limit(limit)
    if not omraade or not omraade.strip():
        raise _Hjaelp("Angiv et område, fx 'Natura 2000 nr. 162', 'H143', 'vandområde 206' eller et navn som 'Vadehavet'.")
    pa = parse_omraade(omraade)
    fra, til = parse_dato(fra_dato), parse_dato(til_dato, slut=True)
    alle = _vocab()["omraader"]
    nn = _norm(pa["navn"]) if pa["navn"] else None
    match = [o for o in alle
             if (pa["type"] is None or o["type"] == pa["type"])
             and (pa["nr"] is None or str(o["nr"]).upper() == pa["nr"].upper())
             and (nn is None or nn in _norm(o["navn"]))]
    if not match:
        navne = [o["navn"] for o in alle if o["navn"]]
        forslag = _forslag(pa["navn"] or omraade, navne) if (pa["navn"] or not pa["nr"]) else []
        tip = (f" Mente du: {', '.join(repr(f) for f in forslag)}?" if forslag else "")
        raise _Hjaelp(f"Intet område i grafen matcher '{omraade}' (tolket som {pa}).{tip} "
                      "Skriv fx 'Natura 2000 nr. 162', 'H143' (habitatområde), 'F95' (fuglebeskyttelsesområde), "
                      "'vandområde 206' eller en del af navnet. Kun områder nævnt i afgørelser er med i grafen.")
    if len(match) > 12:
        top = sorted(match, key=lambda o: -o["antal"])[:10]
        raise _Hjaelp(f"'{omraade}' matcher {len(match)} områder — angiv et nummer eller mere af navnet. Fx: "
                      + "; ".join(f"{o['type']} {o['nr']} {o['navn']}" for o in top))
    rows = db.read(_OMRAADE_AFG, keys=[o["key"] for o in match], fra=fra, til=til, limit=limit)
    oms = [{"type": o["type"], "nr": o["nr"], "navn": o["navn"], "antal_afgoerelser": o["antal"]} for o in match]
    if not rows:
        return _tom("Områderne findes i grafen, men ingen afgørelser matcher datoafgrænsningen.", omraader=oms)
    res = []
    for r in rows:
        res.append(afg_kort(r, omraade=[str(n) for n in (r["onrs"] or []) if n],
                            uddrag=afkort(r["uddrag"], 260)))
    out = {"omraader": oms, "antal_i_alt": rows[0]["total"], "viser": len(res), "sorteret_efter": "dato (nyeste først)",
           "resultater": res}
    note = []
    if any(o["type"] == "natura2000" for o in match):
        note.append("Afgørelser der henviser til tilknyttede habitat- (H), fuglebeskyttelses- (F) eller Ramsar-delområder "
                    "medtages automatisk når sammenhængen er registreret i grafen (DEL_AF_OMRAADE); søg evt. også direkte på H-/F-nr.")
    if rows[0]["total"] > len(res):
        note.append(f"{rows[0]['total'] - len(res)} flere afgørelser; hæv limit eller afgræns med fra_dato.")
    if note:
        out["bemaerkning"] = " ".join(note)
    return out


# ---------------------------------------------------------------------------
# 7. statistik
# ---------------------------------------------------------------------------

DIMENSIONER = ["udfald", "myndighedstype", "myndighed", "emne", "lovomraade", "aar", "klagertype"]

_STAT_ROWS = f"""
MATCH (a:Afgoerelse)
WHERE ($ids IS NULL OR a.id IN $ids) AND {FILTER}
RETURN a.id AS id, a.aar AS aar,
  [(a)-[:HAR_UDFALD]->(u:Udfald) | u.navn] AS udfald,
  [(a)-[:PAAKLAGET_AFGOERELSE_FRA]->(m:Myndighed) | [m.navn, m.type]] AS myn,
  [(a)-[:HAR_EMNE]->(e:Emne) | e.navn] AS emner,
  [(a)-[:I_LOVOMRAADE]->(l:Lovomraade) | l.navn] AS lov,
  [(a)-[:KLAGET_AF]->(kt:KlagerType) | kt.navn] AS klagertyper
"""

_STAT_IDS_TEKST = f"""
CALL db.index.fulltext.queryNodes('afg_tekst', $q) YIELD node AS a
RETURN collect(a.id) AS ids
"""


def _dim_vaerdier(r: dict[str, Any], dim: str) -> list[str]:
    if dim == "udfald":
        return list(dict.fromkeys(r["udfald"]))
    if dim == "myndighedstype":
        return list(dict.fromkeys(m[1] for m in r["myn"] if m[1]))
    if dim == "myndighed":
        return list(dict.fromkeys(m[0] for m in r["myn"]))
    if dim == "emne":
        return list(dict.fromkeys(r["emner"]))
    if dim == "lovomraade":
        return list(dict.fromkeys(r["lov"]))
    if dim == "klagertype":
        return list(dict.fromkeys(r.get("klagertyper") or []))
    return [str(r["aar"])] if r["aar"] else []


@_safe
def statistik(dimension: str, tekst: str | None = None, lovomraade: str | None = None, emne: str | None = None,
              udfald: str | None = None, myndighed: str | None = None, kommune: str | None = None,
              fra_dato: str | None = None, til_dato: str | None = None, limit: int = 25) -> dict[str, Any]:
    """Optællinger pr. dimension med andel afgørelser hvor klager fik medhold."""
    d = _norm(dimension).replace("å", "aa").replace(" ", "")
    d = {"myndigheder": "myndighed", "emner": "emne", "lovomraader": "lovomraade", "år": "aar", "year": "aar",
         "udfaldene": "udfald", "myndighedstyper": "myndighedstype", "lovområde": "lovomraade",
         "klagertyper": "klagertype", "klager": "klagertype"}.get(d, d)
    if d not in DIMENSIONER:
        forslag = difflib.get_close_matches(d, DIMENSIONER, n=2)
        raise _Hjaelp(f"Ukendt dimension '{dimension}'." + (f" Mente du: {', '.join(forslag)}?" if forslag else "")
                      + f" Gyldige: {', '.join(DIMENSIONER)}.")
    limit = _limit(limit, 25, 100)
    p, beskr = _filters(lovomraade, emne, udfald, myndighed, kommune, fra_dato, til_dato)
    ids, tilstand = None, None
    if tekst and tekst.strip():
        forsoeg = lucene_queries(tekst)
        if not forsoeg:
            raise _Hjaelp("Søgeteksten indeholder ingen søgbare ord.")
        for tilstand, lq in forsoeg:
            try:
                ids = db.read(_STAT_IDS_TEKST, q=lq)[0]["ids"]
            except db.QueryError as e:
                raise _Hjaelp(f"Søgeteksten kunne ikke fortolkes ({afkort(str(e), 120)}).") from e
            if ids:
                break
        if not ids:
            return _tom("Ingen afgørelser indeholder søgeteksten, så der er intet at tælle.", dimension=d)
        beskr["tekst"] = tekst
    rows = db.read(_STAT_ROWS, ids=ids, **p)
    if not rows:
        return _tom(_diagnose(None, p, beskr) if any(k != "tekst" for k in beskr) else "Ingen afgørelser matcher.",
                    dimension=d, filtre=beskr)
    flag = {r["navn"]: r["medhold_for_klager"] for r in _vocab()["udfald"]}

    def afgjort_medhold(r):
        fl = [flag.get(u) for u in r["udfald"] if flag.get(u) is not None]
        return (1 if fl else 0), (1 if any(fl) else 0)

    grupper: dict[str, list[dict]] = defaultdict(list)
    uden = 0
    for r in rows:
        vs = _dim_vaerdier(r, d)
        if not vs:
            uden += 1
        for v in vs:
            grupper[v].append(r)
    tabel = []
    for v, rs in grupper.items():
        a_ = sum(afgjort_medhold(r)[0] for r in rs)
        m_ = sum(afgjort_medhold(r)[1] for r in rs)
        row = {"vaerdi": v, "antal": len(rs)}
        if d == "udfald":
            row["medhold_for_klager"] = flag.get(v)
        else:
            row.update({"afgjorte": a_, "medhold": m_,
                        "medhold_andel_pct": round(100 * m_ / a_, 1) if a_ else None})
        tabel.append(row)
    if d == "aar":
        tabel.sort(key=lambda x: x["vaerdi"])
    else:
        tabel.sort(key=lambda x: (-x["antal"], x["vaerdi"]))
    skjult = max(0, len(tabel) - limit) if d != "aar" else 0
    if d != "aar":
        tabel = tabel[:limit]
    tot_a = sum(afgjort_medhold(r)[0] for r in rows)
    tot_m = sum(afgjort_medhold(r)[1] for r in rows)
    out: dict[str, Any] = {
        "dimension": d, "filtre": beskr,
        "total": {"antal_afgoerelser": len(rows), "afgjorte": tot_a, "medhold_for_klager": tot_m,
                  "medhold_andel_pct": round(100 * tot_m / tot_a, 1) if tot_a else None},
        "resultater": tabel,
    }
    noter = ["Medhold-andel = andel af 'afgjorte' (udfald med klart medhold/ikke-medhold) hvor klager fik "
             "medhold (ophævelse, hjemvisning, ændring m.m.); afvisninger og henlæggelser indgår ikke. "
             "En afgørelse kan høre til flere værdier, så rækker kan summe til mere end totalen."]
    if uden:
        out["uden_vaerdi"] = uden
    if skjult:
        noter.append(f"{skjult} flere værdier skjult; hæv limit (max 100).")
    if tilstand == "OR":
        noter.append("Søgeteksten matchede ikke alle ord; talt er afgørelser med mindst ét ord.")
    out["bemaerkning"] = " ".join(noter)
    return out


# ---------------------------------------------------------------------------
# 8. vokabular
# ---------------------------------------------------------------------------

@_safe
def vokabular(type: str = "lovomraader", limit: int = 50) -> dict[str, Any]:
    """Gyldige filterværdier med antal afgørelser."""
    t = _norm(type).replace("å", "aa").replace("ø", "oe").replace("æ", "ae").replace(" ", "")
    t = {"lovomraade": "lovomraader", "emne": "emner", "myndighedstype": "myndighedstyper",
         "retsakt": "retsakter", "love": "retsakter", "klagertype": "klagertyper"}.get(t, t)
    if t not in VOKABULAR_TYPER:
        raise _Hjaelp(f"Ukendt vokabulartype '{type}'. Gyldige: {', '.join(VOKABULAR_TYPER)}.")
    limit = _limit(limit, 50, 200)
    v = _vocab()
    if t == "lovomraader":
        res = [{"navn": r["navn"], "antal": r["antal"]} for r in v["lov"]]
        tip = ("Brug navnet (eller del af det, case-insensitivt) som lovomraade=. 'VVM' = Miljøvurdering af konkrete "
               "projekter. En afgørelse kan have flere lovområder.")
    elif t == "emner":
        res = [
            {k: v_ for k, v_ in {"navn": r["navn"], "kategori": r.get("kategori"), "antal": r["antal"]}.items() if v_ is not None}
            for r in v["emner"]
        ]
        tip = ("Brug som emne= (delstreng virker, fx 'solcelle', 'støj', 'screening'). Emner er keyword-baserede og "
               "opdelt i kategori ('afgoerelsestype' vs. 'aktivitet').")
    elif t == "udfald":
        res = [
            {k: v_ for k, v_ in {
                "navn": r["navn"], "medhold_for_klager": r["medhold_for_klager"],
                "kategori": r.get("kategori"), "antal": r["antal"],
            }.items() if k == "medhold_for_klager" or v_ is not None}
            for r in v["udfald"]
        ]
        tip = ("Brug som udfald= (delstreng virker). 'medhold for klager' samler alle realitetsudfald med "
               "medhold_for_klager=true (ophævelse, hjemvisning, ændring, medhold).")
    elif t == "myndighedstyper":
        c: Counter = Counter()
        n: Counter = Counter()
        for m in v["myn"]:
            c[m["type"]] += 1
            n[m["type"]] += m["antal"]
        res = [{"type": k, "antal_myndigheder": c[k], "antal_afgoerelser": n[k]} for k in sorted(c, key=lambda k: -n[k])]
        top = [m["navn"] for m in v["myn"][:10]]
        tip = ("Myndighedstype bruges i statistik('myndighedstype'). Til filtre bruges myndighedens navn "
               f"(myndighed='Aarhus Kommune'); hyppigste påklagede: {', '.join(top)}.")
    elif t == "klagertyper":
        rows = db.read("MATCH (k:KlagerType) RETURN k.navn AS navn, count{(k)<-[:KLAGET_AF]-()} AS antal "
                       "ORDER BY antal DESC, navn")
        res = [{"navn": r["navn"], "antal": r["antal"]} for r in rows]
        tip = ("Klagertyper stammer fra praksistolkningen (LLM) og kan bruges i statistik('klagertype')."
               if res else "Ingen klagertyper indlæst endnu (kræver mfkn-graph load-praksis).")
    else:  # retsakter
        rows = db.read("MATCH (b:Bestemmelse)<-[:HAR_HJEMMEL|HENVISER_TIL]-(a:Afgoerelse) "
                       "WITH b.retsakt_key AS key, count(DISTINCT a) AS antal, count(DISTINCT b) AS paragraffer "
                       "OPTIONAL MATCH (r:Retsakt {key: key}) "
                       "RETURN key, r.navn AS navn, r.type AS type, r.forkortelse AS forkortelse, antal, paragraffer "
                       "ORDER BY antal DESC LIMIT $limit",
                       limit=limit)
        res = [{k: v_ for k, v_ in r.items() if v_ is not None} for r in rows]
        tip = ("Bestemmelser skrives som '<retsakt> § <nr>' (fx 'mbl § 24 a', 'miljøvurderingsloven § 21', "
               "'habitatdirektivet artikel 6') i praksis_for_bestemmelse. Aliaser: mbl, VVM, hml, nbl.")
    return {"type": t, "antal": len(res), "resultater": res[:limit], "bemaerkning": tip}


# ---------------------------------------------------------------------------
# 9. citerede_domme
# ---------------------------------------------------------------------------

_DOM_RE = re.compile(r"\b([CT])\s*[-–]?\s*(\d{1,4})\s*/\s*(\d{2,4})\b", re.I)


@_safe
def citerede_domme(dom: str | None = None, limit: int = DEFAULT_LIMIT) -> dict[str, Any]:
    """Uden argument: mest citerede domme. Med `dom` (C-sagsnr., navn eller UfR): afgørelser der citerer den."""
    from ..extract.refs import norm_eu_sagsnr

    limit = _limit(limit)
    if not dom or not dom.strip():
        rows = db.read("MATCH (d:Dom)<-[:CITERER_DOM]-(a:Afgoerelse) "
                       "RETURN d.sagsnr AS sagsnr, d.navn AS navn, d.domstol AS domstol, d.dato AS dato, d.ufr AS ufr, "
                       "count(DISTINCT a) AS antal_afgoerelser ORDER BY antal_afgoerelser DESC, sagsnr LIMIT $limit",
                       limit=limit)
        res = [{k: v for k, v in r.items() if v is not None} for r in rows]
        return {"antal_i_alt": len(res), "resultater": res,
                "bemaerkning": "Kald citerede_domme(dom='C-461/13') for at se de afgørelser, der citerer en bestemt dom."}
    m = _DOM_RE.search(dom)
    sagsnr = norm_eu_sagsnr(m.group(1), m.group(2), m.group(3)) if m else None
    doms = db.read("MATCH (d:Dom) WHERE ($sagsnr IS NOT NULL AND d.sagsnr STARTS WITH $sagsnr) "
                   "OR ($sagsnr IS NULL AND (toLower(coalesce(d.navn, '')) CONTAINS $navn "
                   "OR toLower(coalesce(d.ufr, '')) CONTAINS $navn OR toLower(d.sagsnr) CONTAINS $navn)) "
                   "RETURN d.key AS key, d.sagsnr AS sagsnr, d.navn AS navn, d.domstol AS domstol, d.dato AS dato "
                   "ORDER BY d.sagsnr LIMIT 20", sagsnr=sagsnr, navn=dom.strip().lower())
    if not doms:
        top = db.read("MATCH (d:Dom)<-[:CITERER_DOM]-(a:Afgoerelse) RETURN d.sagsnr AS s, d.navn AS n, count(DISTINCT a) AS c "
                      "ORDER BY c DESC LIMIT 8")
        raise _Hjaelp(f"Ingen dom i grafen matcher '{dom}'. Skriv sagsnummer som 'C-461/13' eller dommens kaldenavn (fx 'Weser'). "
                      "Mest citerede: " + "; ".join(f"{t['s']}{' ' + t['n'] if t['n'] else ''} ({t['c']})" for t in top) + ".")
    rows = db.read(f"""
        MATCH (a:Afgoerelse)-[r:CITERER_DOM]->(d:Dom) WHERE d.key IN $keys
        WITH a, collect(DISTINCT d.sagsnr) AS domme, head(collect(r.praemis)) AS praemis, head(collect(r.uddrag)) AS uddrag
        WITH a, domme, praemis, uddrag ORDER BY a.dato DESC
        WITH collect([a, domme, praemis, uddrag]) AS rows
        WITH size(rows) AS total, rows[0..$limit] AS top
        UNWIND top AS r
        WITH total, r[0] AS a, r[1] AS domme, r[2] AS praemis, r[3] AS uddrag
        RETURN total, domme, praemis, uddrag, {AFG_KORT_RETURN}
        ORDER BY a.dato DESC""", keys=[d["key"] for d in doms], limit=limit)
    dommeinfo = [{k: v for k, v in d.items() if v is not None and k != "key"} for d in doms[:5]]
    if not rows:
        return _tom("Dommen findes i grafen, men ingen afgørelser citerer den.", domme=dommeinfo)
    res = [afg_kort(r, dom=(r["domme"] if len(doms) > 1 else None), praemis=r["praemis"],
                    uddrag=afkort(r["uddrag"], 280)) for r in rows]
    out = {"domme": dommeinfo, "antal_i_alt": rows[0]["total"], "viser": len(res),
           "sorteret_efter": "dato (nyeste først)", "resultater": res}
    if rows[0]["total"] > len(res):
        out["bemaerkning"] = f"{rows[0]['total'] - len(res)} flere afgørelser; hæv limit (max 50)."
    return out


# ---------------------------------------------------------------------------
# Praksistolkning: praksislinjer, hent_praksislinje, soeg_retsspoergsmaal (maskinlavede synteser)
# ---------------------------------------------------------------------------

PRAKSIS_NOTE = ("Praksislinjer og praksisudsagn er maskinlavede synteser (LLM) over de enkelte afgørelser. Citér altid "
                "de underliggende afgørelser (jnr, dato, url) og citater, og læs afgørelsen (hent_afgoerelse med "
                "afsnit='naevnets_vurdering') før juridisk brug.")
_INGEN_PRAKSIS = ("Der er endnu ikke indlæst praksistolkning i grafen (ingen {hvad}). Den bygges med "
                  "'mfkn-graph analyse', 'mfkn-graph praksislinjer' og 'mfkn-graph load-praksis' (se docs/PRAKSIS_KOERSEL.md). "
                  "Brug i mellemtiden soeg_afgoerelser, lignende_sager eller praksis_for_bestemmelse.")
_STYRKE_RANK = {"fast_praksis": 0, "begyndende": 1, "uklar_modstridende": 2, "enkeltstaaende": 3}
STYRKER = list(_STYRKE_RANK)
AKTUALITETER = ["gaeldende", "usikker", "foraeldet"]
RS_TYPER = ["materiel_fortolkning", "skoen", "proces", "formalitet", "bevis_oplysning", "eu_ret"]


@_ttl_cache()
def _praksis_meta_cache() -> dict[str, Any] | None:
    try:
        rows = db.read("MATCH (m:Meta {key: 'praksis'}) RETURN properties(m) AS p LIMIT 1")
        return rows[0]["p"] if rows else None
    except db.QueryError:
        return None


def _praksis_embed_mismatch() -> str | None:
    """Returnér forklarende besked hvis praksis-embeddings i grafen er lavet med en anden model end config."""
    meta = _praksis_meta_cache()
    if meta and meta.get("embedding_model") and meta["embedding_model"] != config.EMBEDDING_MODEL:
        return (f"Semantisk søgning i praksislaget blev sprunget over: grafens embeddings er lavet med "
                f"'{meta['embedding_model']}', mens MFKN_EMBEDDING_MODEL er '{config.EMBEDDING_MODEL}' (kun fuldtekst brugt).")
    return None


def _antal_praksis(label: str) -> int:
    try:
        return db.read(f"MATCH (n:{label}) RETURN count(n) AS n")[0]["n"]
    except db.QueryError:
        return 0


_PL_RETURN = """
  p.id AS id, p.titel AS titel, p.styrke AS styrke, p.antal_afgoerelser AS antal_afgoerelser,
  p.periode_fra AS periode_fra, p.periode_til AS periode_til, p.gaeldende_praksis AS gaeldende_praksis,
  p.udvikling AS udvikling, p.model AS model,
  p.aktualitet AS aktualitet, p.aktualitet_begrundelse AS aktualitet_begrundelse,
  p.senest_bekraeftet AS senest_bekraeftet, p.lovskift_efter AS lovskift_efter,
  p.kontrol_status AS kontrol_status, p.kontrol_dato AS kontrol_dato, p.kontrol_begrundelse AS kontrol_begrundelse,
  [(p)-[:VEDROERER]->(x) | coalesce(x.label, x.navn)] AS vedroerer,
  [(p)-[b:BASERET_PAA {rolle: 'ledende'}]->(r:Retsspoergsmaal)-[:I_AFGOERELSE]->(a:Afgoerelse) |
     {rs: r.id, jnr: a.jnr, dato: a.dato, url: a.url, praksisudsagn: r.praksisudsagn,
      citat_verificeret: r.citat_verificeret}] AS ledende
"""


def _pl_kort(r: dict[str, Any], score: float | None = None) -> dict[str, Any]:
    led = sorted(r["ledende"], key=lambda x: str(x.get("dato") or ""), reverse=True)
    out = {"id": r["id"], "titel": r["titel"], "styrke": r["styrke"], "antal_afgoerelser": r["antal_afgoerelser"],
           "periode": f"{str(r['periode_fra'] or '')[:10]} – {str(r['periode_til'] or '')[:10]}",
           "vedroerer": r["vedroerer"], "gaeldende_praksis": afkort(r["gaeldende_praksis"], 900)}
    if r.get("aktualitet"):
        out["aktualitet"] = r["aktualitet"]
    if r.get("aktualitet_begrundelse"):
        out["aktualitet_begrundelse"] = afkort(r["aktualitet_begrundelse"], 300)
    if r.get("senest_bekraeftet"):
        out["senest_bekraeftet"] = str(r["senest_bekraeftet"])[:10]
    if r.get("lovskift_efter"):
        out["lovskift_efter"] = r["lovskift_efter"]
    if r.get("kontrol_status") and r["kontrol_status"] != "ukontrolleret":
        out["kontrol_status"] = r["kontrol_status"]
        if r.get("kontrol_dato"):
            out["kontrol_dato"] = str(r["kontrol_dato"])[:10]
    if r.get("udvikling"):
        out["udvikling"] = afkort(r["udvikling"], 500)
    out["ledende"] = [{"retsspoergsmaal_id": x["rs"],
                       "jnr": ", ".join(x["jnr"]) if isinstance(x["jnr"], list) else x["jnr"],
                       "dato": str(x["dato"])[:10] if x["dato"] else None, "url": x["url"],
                       "praksisudsagn": afkort(x["praksisudsagn"], 260), "citat_verificeret": x["citat_verificeret"]}
                      for x in led[:5]]
    if score is not None:
        out["score"] = round(score, 3)
    return out


@_safe
def praksislinjer(bestemmelse: str | None = None, emne: str | None = None, tekst: str | None = None,
                  styrke: str | None = None, limit: int = DEFAULT_LIMIT,
                  aktualitet: str | None = None) -> dict[str, Any]:
    """Maskinlavede praksislinjer (synteser af nævnets afgørelser) for en bestemmelse, et emne og/eller en tekst."""
    if not _antal_praksis("Praksislinje"):
        return _tom(_INGEN_PRAKSIS.format(hvad="praksislinjer"))
    limit = _limit(limit)
    keys = emner = None
    beskr: dict[str, Any] = {}
    if bestemmelse:
        rows, _parsed = _bestemmelse_keys(bestemmelse)
        keys = [r["key"] for r in rows]
        beskr["bestemmelse"] = [r["label"] for r in rows]
    if emne:
        emner = _match_vaerdi(emne, [r["navn"] for r in _vocab()["emner"]], "emne", "emner", eksakt_foerst=False)
        beskr["emne"] = emner
    styrker = None
    if styrke:
        styrker = [x for x in STYRKER if _norm(x) == _norm(styrke).replace(" ", "_") or _norm(styrke) in _norm(x)]
        if not styrker:
            raise _Hjaelp(f"Ukendt styrke '{styrke}'. Gyldige: {', '.join(STYRKER)}.")
        beskr["styrke"] = styrker
    akt_list = None
    if aktualitet:
        norm_a = _norm(aktualitet).replace("æ", "ae").replace("å", "aa").replace(" ", "_")
        akt_list = [x for x in AKTUALITETER if x == norm_a or norm_a in x]
        if not akt_list:
            raise _Hjaelp(f"Ukendt aktualitet '{aktualitet}'. Gyldige: {', '.join(AKTUALITETER)}.")
        beskr["aktualitet"] = akt_list
    where = """($keys IS NULL OR EXISTS { (p)-[:VEDROERER]->(b:Bestemmelse) WHERE b.key IN $keys })
      AND ($emner IS NULL
           OR EXISTS { (p)-[:VEDROERER]->(e0:Emne) WHERE e0.navn IN $emner }
           OR EXISTS { (p)-[:BASERET_PAA]->(:Retsspoergsmaal)-[:I_AFGOERELSE]->(:Afgoerelse)-[:HAR_EMNE]->(e:Emne)
                       WHERE e.navn IN $emner })
      AND ($styrker IS NULL OR p.styrke IN $styrker)
      AND ($akt IS NULL OR p.aktualitet IN $akt)"""
    par = {"keys": keys, "emner": emner, "styrker": styrker, "akt": akt_list}
    scores: dict[str, float] = {}
    note_v: str | None = None
    if tekst and tekst.strip():
        rows, note_v = _pl_tekstsoeg(tekst, where, par, limit, scores)
        if rows is None:
            return _tom("Søgeteksten indeholder ingen søgbare ord.", filtre=beskr)
        sorteret = "relevans"
    else:
        rows = db.read(f"MATCH (p:Praksislinje) WHERE {where} RETURN {_PL_RETURN}", **par)
        rows.sort(key=lambda r: (_STYRKE_RANK.get(r["styrke"], 9), -(r["antal_afgoerelser"] or 0), r["titel"] or ""))
        sorteret = "styrke og antal afgørelser"
    if not rows:
        extra = f" {note_v}" if note_v else ""
        return _tom("Ingen praksislinjer matcher. Prøv en bredere bestemmelse/tekst, fjern filtre, eller brug "
                    "soeg_retsspoergsmaal / praksis_for_bestemmelse. " + PRAKSIS_NOTE + extra, filtre=beskr)
    total = len(rows)
    res = [_pl_kort(r, scores.get(r["id"])) for r in rows[:limit]]
    out: dict[str, Any] = {"antal_i_alt": total, "viser": len(res), "sorteret_efter": sorteret, "resultater": res}
    if beskr:
        out["filtre"] = beskr
    noter = [PRAKSIS_NOTE]
    if note_v:
        noter.append(note_v)
    if total > len(res):
        noter.append(f"{total - len(res)} flere praksislinjer; indsnævr eller hæv limit.")
    out["bemaerkning"] = " ".join(noter)
    return out


def _pl_tekstsoeg(tekst: str, where: str, par: dict[str, Any], limit: int,
                  scores: dict[str, float]) -> tuple[list[dict[str, Any]] | None, str | None]:
    """Semantisk (vektor) + fuldtekst over praksislinjer, rangeret med reciprocal rank fusion.

    Udvider kandidatvinduet ved aktive filtre, så post-filtrering ikke tømmer vektorresultaterne."""
    from ..search.semantic import _rrf

    filtered = any(v is not None for v in par.values())
    note_v = _praksis_embed_mismatch()
    qvec: list[float] | None = None
    if note_v is None:
        try:
            from ..search.embed import embed_query

            qvec = embed_query(tekst)
        except Exception as e:  # embedding-model utilgængelig: kun fuldtekst
            db.log(f"vektorsøgning i praksislinjer fejlede: {type(e).__name__}: {e}")
            note_v = "Semantisk søgning var ikke tilgængelig; kun fuldtekst brugt."

    fq = lucene_queries(tekst)
    if not fq and qvec is None:
        return None, note_v

    n = max(50, limit * 8)
    vec_rows: list[dict[str, Any]] = []
    ft_rows: list[dict[str, Any]] = []
    while True:
        if qvec is not None:
            try:
                vec_rows = db.read(
                    f"CALL db.index.vector.queryNodes('praksislinje_embedding', $n, $vec) YIELD node AS p, score "
                    f"WHERE {where} RETURN {_PL_RETURN}, score", n=n, vec=qvec, **par)
            except db.QueryError:
                raise
            except Exception as e:
                db.log(f"vektorsøgning i praksislinjer fejlede: {type(e).__name__}: {e}")
                note_v = "Semantisk søgning var ikke tilgængelig; kun fuldtekst brugt."
                qvec = None
                vec_rows = []
        ft_rows = []
        for _tilstand, lq in fq:
            ft_rows = db.read(
                f"CALL db.index.fulltext.queryNodes('praksislinje_tekst', $q, {{limit: $n}}) YIELD node AS p, score "
                f"WHERE {where} RETURN {_PL_RETURN}, score", q=lq, n=n, **par)
            if ft_rows:
                break
        n_unik = len({r["id"] for r in (*vec_rows, *ft_rows)})
        if n_unik >= limit or not filtered or n >= 2000:
            break
        n = min(n * 4, 2000)

    allrows = {r["id"]: r for r in (*ft_rows, *vec_rows)}
    fused = _rrf([{"id": r["id"], "score": r["score"]} for r in vec_rows],
                 [{"id": r["id"], "score": r["score"]} for r in ft_rows])
    out = []
    for f in fused:
        scores[f["id"]] = f["score"]
        out.append(allrows[f["id"]])
    return out, note_v


@_safe
def hent_praksislinje(id: str, max_udsagn: int = 15) -> dict[str, Any]:
    """Én praksislinje med alle underliggende retsspørgsmål, citater og afgørelser (ledende/støttende/afvigende)."""
    if not _antal_praksis("Praksislinje"):
        return _tom(_INGEN_PRAKSIS.format(hvad="praksislinjer"))
    max_udsagn = max(1, min(int(max_udsagn or 15), 60))
    rows = db.read(f"MATCH (p:Praksislinje {{id: $id}}) RETURN {_PL_RETURN}, p.gruppe_navn AS gruppe", id=(id or "").strip())
    if not rows:
        ligner = db.read("MATCH (p:Praksislinje) WHERE p.id STARTS WITH $pre RETURN p.id AS id, p.titel AS titel LIMIT 5",
                         pre=(id or "").strip()[:12])
        return _tom(f"Ingen praksislinje med id '{id}'. Find id'er med praksislinjer(...)."
                    + (" Lignende: " + "; ".join(f"{r['id']} ({r['titel']})" for r in ligner) if ligner else ""))
    p = rows[0]
    ud = db.read("""
        MATCH (p:Praksislinje {id: $id})-[b:BASERET_PAA]->(r:Retsspoergsmaal)-[:I_AFGOERELSE]->(a:Afgoerelse)
        RETURN b.rolle AS rolle, r.id AS rs_id, r.spoergsmaal AS spoergsmaal, r.svar AS svar, r.type AS type,
               r.vaegt AS vaegt, r.praksisudsagn AS praksisudsagn, r.citat AS citat,
               r.citat_verificeret AS citat_verificeret, r.afgoerende_fakta AS afgoerende_fakta,
               a.id AS id, a.jnr AS jnr, a.dato AS dato, a.titel AS titel, a.url AS url,
               [(a)-[:HAR_UDFALD]->(u:Udfald) | u.navn] AS udfald
        ORDER BY a.dato DESC""", id=p["id"])
    out: dict[str, Any] = {k: p[k] for k in ("id", "titel", "styrke", "antal_afgoerelser", "model")}
    out["periode"] = f"{str(p['periode_fra'] or '')[:10]} – {str(p['periode_til'] or '')[:10]}"
    out["vedroerer"] = p["vedroerer"]
    out["gruppe"] = p["gruppe"]
    if p.get("aktualitet"):
        out["aktualitet"] = p["aktualitet"]
    if p.get("aktualitet_begrundelse"):
        out["aktualitet_begrundelse"] = p["aktualitet_begrundelse"]
    if p.get("senest_bekraeftet"):
        out["senest_bekraeftet"] = str(p["senest_bekraeftet"])[:10]
    if p.get("lovskift_efter"):
        out["lovskift_efter"] = p["lovskift_efter"]
    if p.get("kontrol_status") and p["kontrol_status"] != "ukontrolleret":
        out["kontrol_status"] = p["kontrol_status"]
        if p.get("kontrol_dato"):
            out["kontrol_dato"] = str(p["kontrol_dato"])[:10]
        if p.get("kontrol_begrundelse"):
            out["kontrol_begrundelse"] = p["kontrol_begrundelse"]
    out["gaeldende_praksis"] = p["gaeldende_praksis"]
    if p.get("udvikling"):
        out["udvikling"] = p["udvikling"]
    noter = [PRAKSIS_NOTE]
    for rolle in ("ledende", "stoettende", "afvigende"):
        mine = [x for x in ud if x["rolle"] == rolle]
        liste = []
        for x in mine[:max_udsagn]:
            liste.append({
                "retsspoergsmaal_id": x["rs_id"], "spoergsmaal": x["spoergsmaal"], "svar": x["svar"], "type": x["type"],
                "vaegt": x["vaegt"], "praksisudsagn": x["praksisudsagn"], "afgoerende_fakta": x["afgoerende_fakta"],
                "citat": x["citat"], "citat_verificeret": x["citat_verificeret"],
                "afgoerelse": afg_kort({"id": x["id"], "jnr": x["jnr"], "dato": x["dato"], "titel": x["titel"],
                                        "udfald": x["udfald"], "url": x["url"]})})
        out[rolle] = liste
        if len(mine) > max_udsagn:
            noter.append(f"{len(mine) - max_udsagn} flere {rolle} udsagn; hæv max_udsagn (max 60).")
    out["bemaerkning"] = " ".join(noter)
    return out


_RS_COMMON = """
  r.id AS id, r.spoergsmaal AS spoergsmaal, r.svar AS svar, r.type AS type, r.vaegt AS vaegt,
  r.praksisudsagn AS praksisudsagn, r.citat AS citat, r.citat_verificeret AS citat_verificeret,
  [(r)-[:VEDROERER]->(b:Bestemmelse) | b.label] AS bestemmelser,
  a.id AS afg_id, a.jnr AS jnr, a.dato AS dato, a.titel AS titel, a.url AS url,
  [(a)-[:HAR_UDFALD]->(u:Udfald) | u.navn] AS udfald, [(a)-[:I_LOVOMRAADE]->(l:Lovomraade) | l.navn] AS lovomraader,
  [(a)-[:PAAKLAGET_AFGOERELSE_FRA]->(m:Myndighed) | m.navn] AS paaklaget_myndighed"""


def _rs_where() -> str:
    return f"""{FILTER}
      AND ($typer IS NULL OR r.type IN $typer) AND ($vaegt IS NULL OR r.vaegt = $vaegt)
      AND ($verif = false OR r.citat_verificeret = true)
      AND ($keys IS NULL OR EXISTS {{ (r)-[:VEDROERER]->(b:Bestemmelse) WHERE b.key IN $keys }})"""


def _rs_kort(r: dict[str, Any], score: float | None = None) -> dict[str, Any]:
    out = {"id": r["id"], "spoergsmaal": r["spoergsmaal"], "praksisudsagn": r["praksisudsagn"], "svar": afkort(r["svar"], 300),
           "type": r["type"], "vaegt": r["vaegt"], "bestemmelser": r["bestemmelser"], "citat": afkort(r["citat"], 500),
           "citat_verificeret": r["citat_verificeret"],
           "afgoerelse": afg_kort({"id": r["afg_id"], "jnr": r["jnr"], "dato": r["dato"], "titel": r["titel"],
                                   "udfald": r["udfald"], "lovomraader": r["lovomraader"],
                                   "paaklaget_myndighed": r["paaklaget_myndighed"], "url": r["url"]})}
    if score is not None:
        out["score"] = round(score, 3)
    return out


@_safe
def soeg_retsspoergsmaal(tekst: str | None = None, bestemmelse: str | None = None, type: str | None = None,
                         fra_dato: str | None = None, til_dato: str | None = None, udfald: str | None = None,
                         vaegt: str | None = None, kun_verificerede: bool = False,
                         limit: int = DEFAULT_LIMIT, emne: str | None = None, lovomraade: str | None = None,
                         myndighed: str | None = None, klagertype: str | None = None) -> dict[str, Any]:
    """Semantisk + fuldtekst over retsspørgsmål og praksisudsagn (maskinlavede), med filtre."""
    if not _antal_praksis("Retsspoergsmaal"):
        return _tom(_INGEN_PRAKSIS.format(hvad="retsspørgsmål"))
    limit = _limit(limit)
    p, beskr = _filters(lovomraade, emne, udfald, myndighed, None, fra_dato, til_dato, klagertype)
    if bestemmelse:
        rows_b, _ = _bestemmelse_keys(bestemmelse)
        p["keys"] = [r["key"] for r in rows_b]
        beskr["bestemmelse"] = [r["label"] for r in rows_b]
    else:
        p["keys"] = None
    typer = None
    if type:
        typer = [t for t in RS_TYPER if _norm(t) == _norm(type).replace(" ", "_") or _norm(type) in _norm(t)]
        if not typer:
            raise _Hjaelp(f"Ukendt type '{type}'. Gyldige: {', '.join(RS_TYPER)}.")
        beskr["type"] = typer
    if vaegt and vaegt not in ("central", "supplerende"):
        raise _Hjaelp("vaegt skal være 'central' eller 'supplerende'.")
    p.update(typer=typer, vaegt=vaegt, verif=bool(kun_verificerede))
    where = _rs_where()
    scores: dict[str, float] = {}
    note_v: str | None = None
    total_eksakt: int | None = None
    if tekst and tekst.strip():
        from ..search.semantic import _rrf

        filtered = any(v not in (None, False) for v in p.values())
        note_v = _praksis_embed_mismatch()
        qvec: list[float] | None = None
        if note_v is None:
            try:
                from ..search.embed import embed_query

                qvec = embed_query(tekst)
            except Exception as e:
                db.log(f"vektorsøgning i retsspørgsmål fejlede: {type(e).__name__}: {e}")
                note_v = "Semantisk søgning var ikke tilgængelig; kun fuldtekst brugt."

        fq = lucene_queries(tekst)
        if not fq and qvec is None:
            return _tom("Søgeteksten indeholder ingen søgbare ord.", filtre=beskr)

        n = max(60, limit * 10)
        vec_rows: list[dict[str, Any]] = []
        ft_rows: list[dict[str, Any]] = []
        while True:
            if qvec is not None:
                try:
                    vec_rows = db.read(
                        f"CALL db.index.vector.queryNodes('retsspoergsmaal_embedding', $n, $vec) YIELD node AS r, score "
                        f"MATCH (r)-[:I_AFGOERELSE]->(a:Afgoerelse) WHERE {where} RETURN {_RS_COMMON}, score",
                        n=n, vec=qvec, **p)
                except db.QueryError:
                    raise
                except Exception as e:
                    db.log(f"vektorsøgning i retsspørgsmål fejlede: {type(e).__name__}: {e}")
                    note_v = "Semantisk søgning var ikke tilgængelig; kun fuldtekst brugt."
                    qvec = None
                    vec_rows = []
            ft_rows = []
            for _t, lq in fq:
                ft_rows = db.read(
                    f"CALL db.index.fulltext.queryNodes('retsspoergsmaal_tekst', $q, {{limit: $n}}) YIELD node AS r, score "
                    f"MATCH (r)-[:I_AFGOERELSE]->(a:Afgoerelse) WHERE {where} RETURN {_RS_COMMON}, score",
                    q=lq, n=n, **p)
                if ft_rows:
                    break
            n_unik = len({r["id"] for r in (*vec_rows, *ft_rows)})
            if n_unik >= limit or not filtered or n >= 2000:
                break
            n = min(n * 4, 2000)

        allrows = {r["id"]: r for r in (*ft_rows, *vec_rows)}
        fused = _rrf([{"id": r["id"], "score": r["score"]} for r in vec_rows],
                     [{"id": r["id"], "score": r["score"]} for r in ft_rows])
        rows = []
        for f in fused:
            scores[f["id"]] = f["score"]
            rows.append(allrows[f["id"]])
        sorteret = "relevans"
    else:
        cnt = db.read(f"MATCH (r:Retsspoergsmaal)-[:I_AFGOERELSE]->(a:Afgoerelse) WHERE {where} RETURN count(r) AS n", **p)
        total_eksakt = cnt[0]["n"] if cnt else 0
        rows = db.read(f"MATCH (r:Retsspoergsmaal)-[:I_AFGOERELSE]->(a:Afgoerelse) WHERE {where} "
                       f"RETURN {_RS_COMMON} ORDER BY a.dato DESC, r.id LIMIT $limit", limit=limit, **p) if total_eksakt else []
        sorteret = "dato (nyeste først)"
    if not rows:
        extra = f" {note_v}" if note_v else ""
        return _tom("Ingen retsspørgsmål matcher. Prøv færre filtre eller andre ord. " + PRAKSIS_NOTE + extra, filtre=beskr)
    res = [_rs_kort(r, scores.get(r["id"])) for r in rows[:limit]]
    total = total_eksakt if total_eksakt is not None else len(rows)
    out = {"antal_i_alt": total, "viser": len(res), "sorteret_efter": sorteret, "resultater": res}
    if beskr:
        out["filtre"] = beskr
    noter = [PRAKSIS_NOTE]
    if note_v:
        noter.append(note_v)
    if total > len(res):
        noter.append(f"{total - len(res)} flere retsspørgsmål; indsnævr med filtre eller hæv limit.")
    out["bemaerkning"] = " ".join(noter)
    return out
