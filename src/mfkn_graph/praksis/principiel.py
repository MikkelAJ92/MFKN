"""Principielle afgørelser ud fra henvisninger mellem sager (ingen API-kald).

Grafen har `(:Afgoerelse)-[:CITERER_AFGOERELSE]->(:Afgoerelse|:ReferenceAfgoerelse)` fra regex-udtrækket. Men ikke
alle henvisninger er præcedens: en genoptagelse eller hjemvisning henviser til nævnets tidligere afgørelse i samme
sag, og parterne henviser til afgørelser, som nævnet ikke nødvendigvis følger. Her

1. kobles henvisninger, der kun har dato ("Natur- og Miljøklagenævnets afgørelse af 24. juni 2014"), til den
   afgørelse i korpusset, der entydigt har den dato og udsteder;
2. klassificeres hver henvisning ud fra sætningen og afsnittet, den står i:
   `praksis` (nævnet bruger afgørelsen som præcedens), `part` (en part henviser til den), `sagshistorik` (samme
   sag – tælles ikke) eller `ukendt`;
3. scores hver citeret afgørelse: vægtet antal senere afgørelser, der henviser til den (praksis 1, ukendt 0,5,
   part 0,25), plus henvisninger fra retsspørgsmål (nævnets egen begrundelse, trin 1), plus signaler fra
   afgørelsen selv (afgjort af nævnet frem for formanden alene, praksisændring, ledende i praksislinjer).

Resultatet skrives på noderne (`principiel_niveau`, `principiel_score`, `principiel_begrundelse`, `citeret_af_*`),
på kanterne (`kategori`) og til data/llm/principielle.json.
"""
from __future__ import annotations

import json
import logging
import re
import time
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any, Iterable

from .. import config
from ..tools import db
from ..tools.queries import _HEAD_KENDT, _HEAD_NUM, _JNR_RE, _sektionstype

log = logging.getLogger(__name__)
METODE = "principiel/v1"

VAEGT = {"praksis": 1.0, "ukendt": 0.5, "part": 0.25, "sagshistorik": 0.0}
UDSTEDER = {"NMKN": "Natur- og Miljøklagenævnet", "MFKN": "Miljø og Fødevareklagenævnet", "MKN": "Miljøklagenævnet",
            "NKN": "Naturklagenævnet"}

_SAGSHIST = re.compile(
    r"genoptag|anmodning om genoptagelse|i (?:denne|nærværende|samme) sag|nævnets? tidligere afgørelse i sagen|"
    r"sagen (?:blev|var) hjemvist|hjemviste (?:nævnet )?sagen|\bved (?:[\w\- ]+ )?afgørelse af (?:[^.]|(?<=\d)\.){0,80}"
    r"(?:ophævede|hjemviste|stadfæstede|ændrede|afviste)", re.I)
_PART = re.compile(
    r"\b(?:klager(?:ne|en)?|kommunen|ansøger(?:en)?|styrelsen|regionen|virksomheden|foreningen|bygherre(?:n)?|"
    r"anmelder(?:en)?|[A-ZÆØÅ][\wæøå\-]+ (?:Kommune|Region|amt|Amt))\b[^.]{0,100}?"
    r"\b(?:har (?:anført|henvist|gjort gældende|påpeget|oplyst|fremhævet)|anfører|henviser|gør gældende|mener|"
    r"finder ikke)", re.I)
_PRAKSIS = re.compile(  # "^se": fodnoter som "Se Natur- og Miljøklagenævnets afgørelse af …"
    r"praksis|\bjf\.|\bjævnfør|^se\b|\bse (?:også|bl\.a\.|fx|f\.eks\.)|i overensstemmelse med|lighed med|"
    r"har tidligere (?:fastslået|truffet|udtalt|lagt til grund)|tilsvarende (?:sag|afgørelse)|som anført i", re.I)


# --------------------------------------------------------------------------- rene funktioner

def sektioner_med_offset(tekst: str) -> list[tuple[int, str]]:
    """[(startoffset, sektionstype)] ud fra overskriftslinjerne (samme regler som hent_afgoerelse)."""
    ud = [(0, "afgoerelse")]
    pos = 0
    for line in (tekst or "").split("\n"):
        s = line.strip()
        if s and len(s) < 150 and (
                (_HEAD_NUM.match(s) and not s.endswith(",") and not re.match(r"^\d+\.\s+\d", s)
                 and "." not in s[s.find(" "):].rstrip(".")) or _HEAD_KENDT.match(s)):
            ud.append((pos, _sektionstype(s.rstrip("."))))
        pos += len(line) + 1
    return ud


def sektion_ved(sektioner: list[tuple[int, str]], idx: int) -> str:
    typ = "afgoerelse"
    for start, t in sektioner:
        if start > idx:
            break
        typ = t
    return typ


_GRAENSE = re.compile(r"(?<![0-9])(?<!\bjf)(?<!\bnr)(?<!\bstk)(?<!\bpkt)(?<!\bca)(?<!\bbl\.a)(?<!\bf\.eks)(?<!\bmv)"
                      r"(?<!\bsml)(?<!\btidl)(?<!\bbek)(?<!\bvejl)\.\s+(?=[A-ZÆØÅ\d§(])|\n")


def saetning(tekst: str, idx: int, laengde: int) -> str:
    """Sætningen omkring tekst[idx:idx+laengde] (højst ±400 tegn). Punktum efter tal og forkortelser (jf., nr., stk.)
    er ikke sætningsslut."""
    lo, hi = max(0, idx - 400), min(len(tekst), idx + laengde + 300)
    start = lo
    for m in _GRAENSE.finditer(tekst, lo, idx):
        start = m.end()
    m = _GRAENSE.search(tekst, idx + laengde, hi)
    slut = m.start() + (1 if m and tekst[m.start()] == "." else 0) if m else hi
    return " ".join(tekst[start:slut].split())


_STOP = set("i og af til om for med på den det de en et sag sagen afgørelse afgørelsen klage klagen over ved fra "
            "kommunes kommune tilladelse ikke ophævelse hjemvisning stadfæstelse afvisning".split())


def _titelord(t: str | None) -> set[str]:
    return {w for w in re.findall(r"[a-zæøå0-9]{3,}", (t or "").lower()) if w not in _STOP}


def jnr_set(jnr: Iterable[str] | None) -> set[str]:
    """Journalnumre som tokens: '21/05337 og 21/05338' og '18/05348 (tidl.: NMK-10-01054)' giver hvert nummer."""
    return {m for j in (jnr or []) for m in _JNR_RE.findall(str(j))} | {str(j).strip() for j in (jnr or []) if j}


def samme_sag(a: dict[str, Any], b: dict[str, Any]) -> bool:
    """Samme sagsforløb: fælles journalnummer, eller meget ens titler (samme projekt/adresse)."""
    if jnr_set(a.get("jnr")) & jnr_set(b.get("jnr")):
        return True
    ta, tb = _titelord(a.get("titel")), _titelord(b.get("titel"))
    return bool(ta and tb) and len(ta & tb) / len(ta | tb) >= 0.5


def klassificer(saet: str, sektion: str, er_samme_sag: bool) -> str:
    if er_samme_sag or _SAGSHIST.search(saet):
        return "sagshistorik"
    if _PART.search(saet) or sektion in ("klagen", "bemaerkninger"):
        return "part"
    if sektion in ("naevnets_vurdering", "retsgrundlag") or _PRAKSIS.search(saet):
        return "praksis"
    return "ukendt"


@dataclass
class Henvisning:
    fra: str  # citerende Afgoerelse.id
    til: str  # Afgoerelse.id eller ReferenceAfgoerelse.key
    intern: bool
    kategori: str
    fra_dato: str | None = None
    saetning: str = ""
    sektion: str = ""
    kilde: str = "tekst"  # tekst | retsspoergsmaal
    spoergsmaal: str | None = None


@dataclass
class Resultat:
    til: str
    intern: bool
    citerende: dict[str, str] = field(default_factory=dict)  # fra -> bedste kategori
    aar: set[str] = field(default_factory=set)
    spoergsmaal: list[str] = field(default_factory=list)


def _bedste(k1: str | None, k2: str) -> str:
    return k2 if k1 is None or VAEGT[k2] > VAEGT[k1] else k1


def saml(henvisninger: Iterable[Henvisning]) -> dict[str, Resultat]:
    res: dict[str, Resultat] = {}
    for h in henvisninger:
        if h.kategori == "sagshistorik":
            continue
        r = res.setdefault(h.til, Resultat(h.til, h.intern))
        r.citerende[h.fra] = _bedste(r.citerende.get(h.fra), h.kategori)
        if h.fra_dato:
            r.aar.add(str(h.fra_dato)[:4])
        if h.spoergsmaal and h.spoergsmaal not in r.spoergsmaal:
            r.spoergsmaal.append(h.spoergsmaal)
    return res


def pagerank(kanter: dict[tuple[str, str], float], d: float = 0.85, n_iter: int = 60) -> dict[str, float]:
    """Vægtet PageRank (fra -> til). Normaliseret, så gennemsnittet er 1."""
    noder = {x for k in kanter for x in k}
    if not noder:
        return {}
    ud: dict[str, float] = defaultdict(float)
    for (a, _), w in kanter.items():
        ud[a] += w
    pr = {n: 1.0 / len(noder) for n in noder}
    for _ in range(n_iter):
        dangling = sum(pr[n] for n in noder if ud[n] == 0)
        ny = {n: (1 - d) / len(noder) + d * dangling / len(noder) for n in noder}
        for (a, b), w in kanter.items():
            ny[b] += d * pr[a] * w / ud[a]
        pr = ny
    return {n: v * len(noder) for n, v in pr.items()}


def vurder(r: Resultat, meta: dict[str, Any] | None, pr: float = 0.0) -> dict[str, Any]:
    """Score, niveau og begrundelse for én citeret afgørelse (meta: afgørelsens egne signaler, hvis i korpus)."""
    k = defaultdict(int)
    for kat in r.citerende.values():
        k[kat] += 1
    vaegtet = sum(VAEGT[kat] for kat in r.citerende.values())
    meta = meta or {}
    naevnet = meta.get("afgjort_af") == "naevnet"
    aendring = bool(meta.get("praksisaendring"))
    ledende = int(meta.get("ledende_fast_praksis") or 0)
    score = vaegtet + 1.5 * naevnet + 1.0 * aendring + 0.25 * min(ledende, 8)
    if vaegtet >= 3:
        niveau = "principiel"
    elif vaegtet >= 1.5 or (naevnet and vaegtet >= 1) or aendring:
        niveau = "sandsynlig"
    elif vaegtet >= 1 or naevnet:
        niveau = "mulig"
    else:
        niveau = None
    aar = sorted(r.aar)
    begr = []
    if r.citerende:
        dele = [f"{k[x]} {t}" for x, t in (("praksis", "i nævnets begrundelse/som præcedens"), ("ukendt", "uden klar kontekst"),
                                           ("part", "af parterne")) if k[x]]
        begr.append(f"henvist til af {len(r.citerende)} senere afgørelser ({', '.join(dele)})"
                    + (f", {aar[0]}–{aar[-1]}" if len(aar) > 1 else f", {aar[0]}" if aar else ""))
    if naevnet:
        begr.append("afgjort af nævnet, ikke af formanden alene")
    if aendring:
        begr.append("praksisændring ifølge analysen (trin 1)")
    if ledende:
        begr.append(f"ledende afgørelse i {ledende} praksislinjer med fast praksis")
    return {"principiel_niveau": niveau, "principiel_score": round(score, 2), "principiel_begrundelse": begr,
            "citeret_af": len(r.citerende), "citeret_af_praksis": k["praksis"], "citeret_af_part": k["part"],
            "citeret_af_ukendt": k["ukendt"], "citeret_vaegtet": round(vaegtet, 2),
            "citeret_fra_aar": aar[0] if aar else None, "citeret_til_aar": aar[-1] if aar else None,
            "citations_pagerank": round(pr, 3)}


# --------------------------------------------------------------------------- graf

_META = """
MATCH (a:Afgoerelse)
OPTIONAL MATCH (p:Praksislinje {styrke: 'fast_praksis'})-[:BASERET_PAA {rolle: 'ledende'}]->(:Retsspoergsmaal)-[:I_AFGOERELSE]->(a)
RETURN a.id AS id, toString(a.dato) AS dato, a.jnr AS jnr, a.titel AS titel, a.udsteder AS udsteder,
  a.afgjort_af AS afgjort_af, a.praksisaendring AS praksisaendring, count(DISTINCT p) AS ledende_fast_praksis
"""
_CIT = """
MATCH (a:Afgoerelse)-[c:CITERER_AFGOERELSE]->(b)
WHERE coalesce(c.metode, '') <> $metode
RETURN a.id AS fra, elementId(c) AS cid, c.raw AS raw, c.uddrag AS uddrag, b:Afgoerelse AS intern,
  coalesce(b.id, b.key) AS til, b.jnr AS bjnr, b.dato AS bdato, b.udsteder AS budsteder
"""
_RS = """
MATCH (r:Retsspoergsmaal)-[:CITERER_AFGOERELSE|HENVISER_TIL]->(b:Afgoerelse), (r)-[:I_AFGOERELSE]->(a:Afgoerelse)
WHERE a <> b
RETURN a.id AS fra, b.id AS til, r.spoergsmaal AS spoergsmaal
"""


def _datoindeks(meta: dict[str, dict]) -> dict[tuple[str, str], list[str]]:
    idx: dict[tuple[str, str], list[str]] = defaultdict(list)
    for m in meta.values():
        idx[(m["dato"], m["udsteder"])].append(m["id"])
        idx[(m["dato"], "*")].append(m["id"])
    return idx


def vaelg_kandidat(kand: list[dict[str, Any]], kontekst: str) -> str | None:
    """Vælg den afgørelse (samme dato/udsteder), en henvisning kun med dato peger på: den eneste kandidat; ellers den
    eneste, hvis journalnummer står i sætningen; ellers den eneste med flest fælles titelord (mindst to)."""
    if not kand:
        return None
    if len(kand) == 1 or all(jnr_set(k.get("jnr")) & jnr_set(kand[0].get("jnr")) for k in kand):
        return min(k["id"] for k in kand)  # én afgørelse (evt. publiceret flere gange)
    med_jnr = [k for k in kand if any(j in kontekst for j in jnr_set(k.get("jnr")))]
    if len(med_jnr) == 1:
        return med_jnr[0]["id"]
    ord_ = _titelord(kontekst)
    score = sorted(((len(_titelord(k.get("titel")) & ord_), k["id"]) for k in kand), reverse=True)
    if score[0][0] >= 2 and score[0][0] > score[1][0]:
        return score[0][1]
    return None


def find_henvisninger(meta: dict[str, dict], tekster: dict[str, str], cit: list[dict], rs: list[dict],
                      ) -> tuple[list[Henvisning], dict[str, str], dict[str, str]]:
    """-> (henvisninger, nye datomatch {cid: afg_id}, kategori pr. kant {cid: kategori})."""
    didx = _datoindeks(meta)
    jidx: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for m in meta.values():
        for j in jnr_set(m.get("jnr")):
            jidx[j].append(m)
    sekt_cache: dict[str, list[tuple[int, str]]] = {}
    ud: list[Henvisning] = []
    datomatch: dict[str, str] = {}
    kat_kant: dict[str, str] = {}
    for c in cit:
        a = meta.get(c["fra"])
        if not a:
            continue
        tekst = tekster.get(a["id"]) or ""
        raw = c["raw"] or ""
        i = tekst.find(raw) if raw else -1
        if i < 0 and c["uddrag"]:
            i = tekst.find(c["uddrag"][:60])
        if i >= 0:
            if a["id"] not in sekt_cache:
                sekt_cache[a["id"]] = sektioner_med_offset(tekst)
            s, sekt = saetning(tekst, i, len(raw)), sektion_ved(sekt_cache[a["id"]], i)
        else:
            s, sekt = " ".join((c["uddrag"] or raw).split()), ""
        til, intern = c["til"], c["intern"]
        b: dict[str, Any] = meta.get(til, {}) if intern else {"jnr": [c["bjnr"]] if c["bjnr"] else [], "dato": c["bdato"]}
        if not intern and c["bjnr"]:  # journalnummer, der står anderledes i korpus ('21/05337 og 21/05338')
            valgt = vaelg_kandidat([k for j in jnr_set([c["bjnr"]]) for k in jidx.get(j, []) if k["id"] != a["id"]], s)
            if valgt:
                til, intern, b = valgt, True, meta[valgt]
                datomatch[c["cid"]] = til
        elif not intern and c["bdato"]:  # kun dato: forsøg entydig kobling
            kand = didx.get((str(c["bdato"]), UDSTEDER.get(c["budsteder"] or "", "?"))) or \
                (didx.get((str(c["bdato"]), "*")) if not c["budsteder"] else None) or []
            valgt = vaelg_kandidat([meta[k] for k in kand if k != a["id"]], f"{s} {c['uddrag'] or ''}")
            if valgt:
                til, intern, b = valgt, True, meta[valgt]
                datomatch[c["cid"]] = til
        bdato = b.get("dato")
        if bdato and a["dato"] and str(bdato) >= str(a["dato"]):
            kat = "sagshistorik"  # en senere (eller samme dags) afgørelse er ikke præcedens
        else:
            kat = klassificer(s, sekt, samme_sag(a, b))
        kat_kant[c["cid"]] = kat
        ud.append(Henvisning(a["id"], til, intern, kat, a["dato"], s, sekt))
    for r in rs:
        a, b = meta.get(r["fra"]), meta.get(r["til"])
        if not a or not b or (b["dato"] and a["dato"] and str(b["dato"]) >= str(a["dato"])) or samme_sag(a, b):
            continue
        ud.append(Henvisning(a["id"], b["id"], True, "praksis", a["dato"], kilde="retsspoergsmaal",
                             spoergsmaal=r["spoergsmaal"]))
    return ud, datomatch, kat_kant


def beregn(meta: dict[str, dict], henv: list[Henvisning]) -> dict[str, dict[str, Any]]:
    res = saml(henv)
    kanter: dict[tuple[str, str], float] = defaultdict(float)
    for r in res.values():
        if r.intern:
            for fra, kat in r.citerende.items():
                kanter[(fra, r.til)] = max(kanter[(fra, r.til)], VAEGT[kat])
    pr = pagerank({k: v for k, v in kanter.items() if v > 0})
    ud = {}
    for til, r in res.items():
        v = vurder(r, meta.get(til) if r.intern else None, pr.get(til, 0.0))
        v.update(intern=r.intern, spoergsmaal=r.spoergsmaal[:5])
        ud[til] = v
    for id_, m in meta.items():  # signaler uden henvisninger (fx afgjort af nævnet)
        if id_ not in ud:
            v = vurder(Resultat(id_, True), m)
            if v["principiel_niveau"]:
                v.update(intern=True, spoergsmaal=[])
                ud[id_] = v
    return ud


_SET_AFG = """
UNWIND $rows AS row MATCH (a:Afgoerelse {id: row.id})
SET a += row.p, a.principiel_metode = $metode
"""
_SET_REF = """
UNWIND $rows AS row MATCH (r:ReferenceAfgoerelse {key: row.id})
SET r += row.p, r.principiel_metode = $metode
"""
_SET_KAT = "UNWIND $rows AS row MATCH ()-[c]->() WHERE elementId(c) = row.cid SET c.kategori = row.kat"
_NY_KANT = """
UNWIND $rows AS row
MATCH (a:Afgoerelse)-[c]->(:ReferenceAfgoerelse) WHERE elementId(c) = row.cid
MATCH (b:Afgoerelse {id: row.til})
MERGE (a)-[n:CITERER_AFGOERELSE {metode: $metode}]->(b)
SET n.raw = c.raw, n.uddrag = c.uddrag, n.kategori = row.kat, n.koblet_via = 'jnr/dato'
"""
_NULSTIL = """
MATCH (n) WHERE (n:Afgoerelse OR n:ReferenceAfgoerelse) AND n.principiel_metode IS NOT NULL
REMOVE n.principiel_niveau, n.principiel_score, n.principiel_begrundelse, n.citeret_af, n.citeret_af_praksis,
  n.citeret_af_part, n.citeret_af_ukendt, n.citeret_vaegtet, n.citeret_fra_aar, n.citeret_til_aar,
  n.citations_pagerank, n.principiel_metode
"""


def _skriv(query: str, rows: list | None = None, **params: Any) -> None:
    """Skriv til grafen (db-modulet er skrivebeskyttet, fordi MCP-serveren bruger det). rows sendes i bidder."""
    from neo4j import RoutingControl

    drv, database = db.get_driver(), db.settings()["database"]
    if rows is None:
        drv.execute_query(query, parameters_=params, database_=database, routing_=RoutingControl.WRITE)
        return
    for i in range(0, len(rows), 2000):
        drv.execute_query(query, parameters_={**params, "rows": rows[i:i + 2000]}, database_=database,
                          routing_=RoutingControl.WRITE)


def koer(out=print) -> dict[str, Any]:
    t0 = time.time()
    meta = {r["id"]: r for r in db.read(_META)}
    cit = db.read(_CIT, metode=METODE)
    rs = db.read(_RS)
    fra_ids = sorted({c["fra"] for c in cit})
    tekster: dict[str, str] = {}
    for i in range(0, len(fra_ids), 300):
        for r in db.read("MATCH (a:Afgoerelse) WHERE a.id IN $ids RETURN a.id AS id, a.tekst AS t", ids=fra_ids[i:i + 300]):
            tekster[r["id"]] = r["t"] or ""
    henv, datomatch, kat_kant = find_henvisninger(meta, tekster, cit, rs)
    res = beregn(meta, henv)

    _skriv(_NULSTIL)
    _skriv("MATCH ()-[n:CITERER_AFGOERELSE {metode: $metode}]->() DELETE n", metode=METODE)
    _skriv(_SET_KAT, rows=[{"cid": k, "kat": v} for k, v in kat_kant.items()])
    _skriv(_NY_KANT, metode=METODE, rows=[{"cid": k, "til": v, "kat": kat_kant[k]} for k, v in datomatch.items()])
    felter = lambda v: {k: x for k, x in v.items() if k not in ("intern", "spoergsmaal")}
    _skriv(_SET_AFG, metode=METODE, rows=[{"id": k, "p": felter(v)} for k, v in res.items() if v["intern"]])
    _skriv(_SET_REF, metode=METODE, rows=[{"id": k, "p": felter(v)} for k, v in res.items() if not v["intern"]])

    kat = defaultdict(int)
    for h in henv:
        kat[h.kategori] += 1
    niv = defaultdict(int)
    for v in res.values():
        if v["intern"]:
            niv[v["principiel_niveau"]] += 1
    top_int = sorted((k for k, v in res.items() if v["intern"] and v["principiel_niveau"]),
                     key=lambda k: -res[k]["principiel_score"])
    top_ext = sorted((k for k, v in res.items() if not v["intern"] and v["citeret_vaegtet"] >= 2),
                     key=lambda k: -res[k]["citeret_vaegtet"])
    rapport = {"metode": METODE, "dato": time.strftime("%Y-%m-%d"),
               "henvisninger": len(henv), "kategorier": dict(kat), "koblet_via_dato": len(datomatch),
               "niveauer": {str(k): v for k, v in niv.items()},
               "principielle": [dict(id=k, jnr=meta[k]["jnr"], dato=meta[k]["dato"], titel=meta[k]["titel"], **res[k])
                                for k in top_int],
               "eksterne": [dict(key=k, **res[k]) for k in top_ext]}
    sti = config.DATA_DIR / "llm" / "principielle.json"
    sti.parent.mkdir(parents=True, exist_ok=True)
    sti.write_text(json.dumps(rapport, ensure_ascii=False, indent=1, default=str))
    out(f"{len(henv)} henvisninger ({dict(kat)}); {len(datomatch)} ekstra koblet til korpus (jnr-varianter/dato).")
    out(f"Afgørelser i korpus: {dict(niv)}; eksterne sager henvist til ≥2 (vægtet): {len(top_ext)}.")
    for k in top_int[:15]:
        v = res[k]
        out(f"  {v['principiel_score']:5.1f} {v['principiel_niveau']:<11} {', '.join(meta[k]['jnr'] or [])} "
            f"{meta[k]['dato']} {(meta[k]['titel'] or '')[:70]}")
    out(f"Skrevet til grafen og {sti} ({time.time() - t0:.0f} s).")
    return rapport
