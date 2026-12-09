"""Eksportér grafen til en statisk viewer (HTML + JavaScript-datafiler), der virker uden Neo4j og uden server.

Siden kan åbnes direkte fra disken (index.html), serveres af `mfkn-graph viewer` eller lægges på en hvilken som
helst statisk webserver. Data ligger som JavaScript-filer (JSONP), fordi browsere ikke må `fetch()` lokale filer:

    data/indeks.js        alle afgørelser, praksislinjer og bestemmelser i kort form (til søgning og lister)
    data/a/NN.js          detaljer for afgørelser (spand NN), fx retsspørgsmål og henvisninger
    data/p/NN.js          detaljer for praksislinjer (udsagn, lovskift, overlap)
    data/b/NN.js          detaljer for bestemmelser (afgørelser og praksislinjer)
    data/t/NN.js          nævnets begrundelse i fuld tekst (gzip+base64, samme spand som data/a), se begrundelse.py

Afgørelser, praksislinjer og bestemmelser refereres med deres plads i indekset (heltal), så filerne er små.
Af selve afgørelsesteksten eksporteres kun nævnets begrundelse; viewer'en linker til hele afgørelsen på mfkn.naevneneshus.dk.
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
import shutil
import time
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from ..praksis import efterbehandling, lovhistorik
from ..tools import db
from . import begrundelse

log = logging.getLogger(__name__)

STATIC = Path(__file__).parent / "static"
SPANDE = {"a": 96, "p": 64, "b": 32}  # antal datafiler pr. type (holder hver fil på ~100-400 kB)
STYRKER = ["fast_praksis", "begyndende", "uklar_modstridende", "enkeltstaaende"]
AKTUALITET = ["gaeldende", "usikker", "forladt"]
NIVEAUER = ["principiel", "sandsynlig", "mulig"]
KATEGORIER = ["praksis", "part", "ukendt", "sagshistorik"]
ROLLER = ["ledende", "stoettende", "afvigende"]


def spand(noegle: str, n: int) -> int:
    return int(hashlib.sha1(noegle.encode("utf-8")).hexdigest()[:8], 16) % n


def _kode(v: Any, liste: list[str]) -> int:
    return liste.index(v) if v in liste else -1


def _d(x: Any) -> str | None:
    return str(x)[:10] if x else None


_RS_REF = re.compile(r"\s*\[(?:[0-9a-f][0-9a-f-]{35}#rs\d+(?:,\s*)?)+\]")


def _afkort(s: Any, n: int) -> str:
    s = " ".join(_RS_REF.sub("", str(s or "")).split())
    return s if len(s) <= n else s[: n - 1].rstrip() + "…"


# --------------------------------------------------------------------------- forespørgsler

_AFG = """
MATCH (a:Afgoerelse)
RETURN a.id AS id, a.jnr AS jnr, a.dato AS dato, a.titel AS titel, a.principiel_niveau AS niveau,
       a.principiel_score AS score, a.principiel_begrundelse AS begrundelse,
       coalesce(a.analyse_resume, a.resume) AS resume, a.projekttype AS projekttype,
       a.praksisaendring AS aendres, a.praksisaendring_begrundelse AS aendres_begr,
       a.er_naevnsafgoerelse AS naevn, a.indbragt_for_domstol AS domstol,
       [(a)-[:HAR_UDFALD]->(u:Udfald) | u.navn] AS udfald,
       [(a)-[:I_LOVOMRAADE]->(l:Lovomraade) | l.navn] AS lovomr,
       [(a)-[:HAR_EMNE]->(e:Emne) | e.navn] AS emner,
       [(a)-[:PAAKLAGET_AFGOERELSE_FRA]->(m:Myndighed) | m.navn] AS myndighed,
       [(a)-[:I_KOMMUNE]->(k:Kommune) | k.navn] AS kommuner
ORDER BY a.dato, a.id"""

_BEST = """
MATCH (b:Bestemmelse)
WITH b, [(b)<-[:HENVISER_TIL]-(a:Afgoerelse) | a.id]
        + [(b)<-[:VEDROERER]-(:Retsspoergsmaal)-[:I_AFGOERELSE]->(a:Afgoerelse) | a.id] AS henv, [(b)<-[:HAR_HJEMMEL]-(a:Afgoerelse) | a.id] AS hj,
     [(b)<-[:VEDROERER]-(p:Praksislinje) | p.id] AS pl
WHERE size(henv) + size(hj) >= 2 OR size(pl) > 0
OPTIONAL MATCH (b)-[:DEL_AF]->(r:Retsakt)
RETURN b.key AS key, b.label AS label, b.retsakt_key AS retsakt, r.navn AS retsakt_navn, r.type AS retsakt_type,
       henv, hj, pl
ORDER BY b.key"""

_RS = """
MATCH (r:Retsspoergsmaal)-[:I_AFGOERELSE]->(a:Afgoerelse)
RETURN a.id AS afg, r.id AS id, r.spoergsmaal AS s, r.svar AS sv, r.praksisudsagn AS u, r.citat AS c,
       r.citat_verificeret AS v, r.type AS t, r.vaegt AS w, [(r)-[:VEDROERER]->(b:Bestemmelse) | b.key] AS b"""

_CIT = """
MATCH (a:Afgoerelse)-[c:CITERER_AFGOERELSE]->(x)
RETURN a.id AS fra, x.id AS til, x.key AS ref, labels(x)[0] AS label, c.kategori AS kat, c.uddrag AS uddrag,
       x.raw AS raw, x.dato AS dato, x.udsteder AS udsteder"""

_REF = """
MATCH (r:ReferenceAfgoerelse) WHERE r.principiel_niveau IS NOT NULL
RETURN r.key AS key, r.principiel_niveau AS niveau, r.principiel_score AS score"""

_PL = """
MATCH (p:Praksislinje)
RETURN p.id AS id, p.titel AS titel, p.styrke AS styrke, p.periode_fra AS fra, p.periode_til AS til,
       p.senest_bekraeftet AS senest, p.aktualitet AS akt, p.aktualitet_begrundelse AS akt_begr,
       p.aktualitet_advarsler AS advarsler, p.lovskift_efter AS lovskift_efter, p.antal_afgoerelser AS antal,
       p.gaeldende_praksis AS gp, p.udvikling AS udv, p.dublet_af AS dublet_af, p.gruppe_navn AS gruppe, p.qa AS qa,
       [(p)-[:VEDROERER]->(x) | coalesce(x.key, 'emne:' + x.navn)] AS vedr,
       [(p)-[b:BASERET_PAA]->(r:Retsspoergsmaal)-[:I_AFGOERELSE]->(a:Afgoerelse) | [a.id, b.rolle, r.id]] AS udsagn,
       [(p)-[o:OVERLAPPER_MED]-(q:Praksislinje) | [q.id, o.score, o.dublet]] AS ov
ORDER BY p.id"""


# --------------------------------------------------------------------------- opbygning

RETSAKT_TYPER = ["lov", "bekendtgoerelse", "direktiv", "forordning", "konvention"]
_LED = {"§": 0, "art.": 1, "artikel": 1, "bilag": 2}


def lovorden(r: dict[str, Any]) -> tuple:
    """Sortering efter lovgivning: retsaktens type (love, bekendtgørelser, EU-regler, konventioner), retsaktens navn,
    og derefter paragrafferne i lovens egen rækkefølge (§ 2 < § 10 < § 19 < § 19 a; §§ før artikler før bilag)."""
    rk = r.get("retsakt") or ""
    navn = (r.get("retsakt_navn") or rk).lower()
    typ = RETSAKT_TYPER.index(r["retsakt_type"]) if r.get("retsakt_type") in RETSAKT_TYPER else len(RETSAKT_TYPER)
    rest = (r["key"][len(rk):] if rk and r["key"].startswith(rk) else r["key"]).strip()
    led = next((v for k, v in _LED.items() if rest.lower().startswith(k)), 3)
    dele = tuple((0, int(t), "") if t.isdigit() else (1, 0, t) for t in re.findall(r"\d+|[a-zæøå]+", rest.lower())
                 if t not in ("art", "artikel", "bilag", "stk", "nr"))
    return (typ, navn, rk, led, dele)


def byg(rader: dict[str, list[dict[str, Any]]], eksporteret: str | None = None) -> dict[str, Any]:
    """Rå rækker fra forespørgslerne -> {indeks, a: {spand: {i: detalje}}, p: {...}, b: {...}}. Ren funktion (testbar)."""
    afg, pls = rader["afg"], rader["pl"]
    best = sorted(rader["best"], key=lovorden)
    ai = {r["id"]: i for i, r in enumerate(afg)}
    pi = {r["id"]: i for i, r in enumerate(pls)}
    bi = {r["key"]: i for i, r in enumerate(best)}
    udfald = sorted({u for r in afg for u in r["udfald"] or []})
    lovomr = sorted({u for r in afg for u in r["lovomr"] or []})
    ui, li = {u: i for i, u in enumerate(udfald)}, {u: i for i, u in enumerate(lovomr)}
    retsakter = list(dict.fromkeys((r.get("retsakt") or r["key"], r.get("retsakt_navn") or r.get("retsakt") or r["key"],
                                    r.get("retsakt_type") or "") for r in best))
    ra = {k: i for i, (k, _n, _t) in enumerate(retsakter)}

    def ba(i: int) -> int:
        return spand(afg[i]["id"], SPANDE["a"])

    indeks: dict[str, Any] = {
        "eksporteret": eksporteret or datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
        "udfald": udfald, "lovomraader": lovomr, "styrker": STYRKER, "aktualitet": AKTUALITET,
        "niveauer": NIVEAUER, "kategorier": KATEGORIER, "roller": ROLLER, "spande": SPANDE,
        # [uuid, jnr, dato, titel, udfald[], lovområder[], niveau, score, spand]
        "afg": [[r["id"], ", ".join(r["jnr"] or []) if isinstance(r["jnr"], list) else (r["jnr"] or ""), _d(r["dato"]),
                 r["titel"] or "", [ui[u] for u in r["udfald"] or []], [li[x] for x in r["lovomr"] or []],
                 _kode(r["niveau"], NIVEAUER), round(r["score"] or 0, 2), ba(i)] for i, r in enumerate(afg)],
        # [id, titel, styrke, fra, til, aktualitet, antal afgørelser, antal advarsler, dublet_af, spand, uddrag]
        "pl": [[r["id"], r["titel"] or "", _kode(r["styrke"], STYRKER), _d(r["fra"]), _d(r["til"]),
                _kode(r["akt"], AKTUALITET), r["antal"] or 0, len(r["advarsler"] or []),
                pi.get(r["dublet_af"], -1), spand(r["id"], SPANDE["p"]), _afkort(r["gp"], 220)] for r in pls],
        # [key, label, antal afgørelser, antal praksislinjer, spand, retsakt]; sorteret efter lovgivning (lovorden)
        "best": [[r["key"], r["label"] or r["key"], len(set(r["henv"]) | set(r["hj"])), len(set(r["pl"])),
                  spand(r["key"], SPANDE["b"]), ra[r.get("retsakt") or r["key"]]] for r in best],
        # [key, navn, type]
        "retsakter": [list(x) for x in retsakter],
        "ekstern": [],  # [nøgle, tekst, dato, udsteder, niveau, score, antal henvisninger] for eksterne sager
    }

    # --- afgørelser
    rs_pr: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for r in rader["rs"]:
        rs_pr[r["afg"]].append(r)
    ud: dict[int, list] = defaultdict(list)
    ind: dict[int, list] = defaultdict(list)
    ekstern: dict[str, int] = {}
    ref_niv = {r["key"]: r for r in rader.get("ref", [])}
    for c in rader["cit"]:
        fra = ai.get(c["fra"])
        if fra is None:
            continue
        kat = _kode(c["kat"], KATEGORIER)
        uddrag = _afkort(c["uddrag"], 300) if c["uddrag"] else None
        if c["label"] == "Afgoerelse" and c["til"] in ai:
            til = ai[c["til"]]
            ud[fra].append([til, kat, uddrag])
            ind[til].append([fra, kat, uddrag])
        elif c["ref"]:
            if c["ref"] not in ekstern:
                ekstern[c["ref"]] = len(indeks["ekstern"])
                rn = ref_niv.get(c["ref"]) or {}
                indeks["ekstern"].append([c["ref"], _afkort(c["raw"], 160), _d(c["dato"]), c["udsteder"],
                                          _kode(rn.get("niveau"), NIVEAUER), round(rn.get("score") or 0, 2), 0])
            e = ekstern[c["ref"]]
            if kat != KATEGORIER.index("sagshistorik"):
                indeks["ekstern"][e][6] += 1
            ud[fra].append([-1 - e, kat, uddrag])  # negativ: ekstern sag nr. -1-e
    henv: dict[int, list] = defaultdict(list)
    for j, r in enumerate(best):
        for aid in set(r["henv"]) | set(r["hj"]):
            if aid in ai:
                henv[ai[aid]].append([j, 1 if aid in set(r["hj"]) else 0])
    pl_pr_afg: dict[int, list] = defaultdict(list)
    for j, p in enumerate(pls):
        set_ = {}
        for aid, rolle, _rs in p["udsagn"]:
            if aid in ai:
                k = ai[aid]
                set_[k] = min(set_.get(k, 9), _kode(rolle, ROLLER) if rolle in ROLLER else 9)
        for k, rolle in set_.items():
            pl_pr_afg[k].append([j, rolle])

    def rs_nr(rid: str) -> int:
        try:
            return int(rid.rsplit("#rs", 1)[1])
        except (IndexError, ValueError):
            return 0

    a_sp: dict[int, dict[int, Any]] = defaultdict(dict)
    fuld_a: list[str] = []
    for i, r in enumerate(afg):
        det: dict[str, Any] = {}
        if r["resume"]:
            det["resume"] = r["resume"]
        for k in ("emner", "myndighed", "kommuner"):
            if r[k]:
                det[k] = r[k]
        if r["projekttype"]:
            det["projekttype"] = r["projekttype"]
        if r["aendres"]:
            det["aendring"] = r["aendres_begr"] or True
        if r["naevn"] is not None:
            det["naevn"] = bool(r["naevn"])
        if r["domstol"]:
            det["domstol"] = True
        if r["begrundelse"]:
            det["principiel"] = r["begrundelse"] if isinstance(r["begrundelse"], list) else [r["begrundelse"]]
        rs = sorted(rs_pr.get(r["id"], []), key=lambda x: rs_nr(x["id"]))
        if rs:
            det["rs"] = [{"s": x["s"], "sv": x["sv"], "u": x["u"], "c": x["c"], "v": bool(x["v"]), "t": x["t"],
                          "w": x["w"], "b": [bi[k] for k in x["b"] or [] if k in bi]} for x in rs]
        if ud.get(i):
            det["ud"] = ud[i]
        if ind.get(i):
            det["ind"] = ind[i]
        if henv.get(i):
            det["best"] = sorted(henv[i])  # indekset er sorteret efter lovgivning
        if pl_pr_afg.get(i):
            det["pl"] = sorted(pl_pr_afg[i], key=lambda x: (x[1], x[0]))
        a_sp[ba(i)][i] = det
        # fuldtekst til søgning (Spørg-siden): resumé, emner, retsspørgsmål og praksisudsagn
        fuld_a.append(" ".join(filter(None, [r["resume"], " ".join(r["emner"] or []), r["projekttype"],
                                            " ".join(r["myndighed"] or []), " ".join(r["kommuner"] or []),
                                            *(f'{x["s"] or ""} {x["u"] or ""}' for x in rs)]))[:2000])

    # --- praksislinjer
    rs_tekst = {x["id"]: x for x in rader["rs"]}
    p_sp: dict[int, dict[int, Any]] = defaultdict(dict)
    fuld_p: list[str] = []
    for j, p in enumerate(pls):
        typ, key = efterbehandling.gruppe_fra_navn(p["gruppe"])
        udsagn = []
        for aid, rolle, rid in p["udsagn"]:
            if aid not in ai:
                continue
            x = rs_tekst.get(rid) or {}
            # [afgørelse, rolle, retsspørgsmål nr. (citat m.m. hentes fra afgørelsens datafil), praksisudsagn]
            udsagn.append([ai[aid], _kode(rolle, ROLLER), rs_nr(rid), x.get("u")])
        udsagn.sort(key=lambda u: (indeks["afg"][u[0]][2] or "", u[1]))
        det = {"gp": p["gp"], "udv": p["udv"], "akt_begr": p["akt_begr"], "senest": _d(p["senest"]),
               "advarsler": p["advarsler"] or [], "gruppe": p["gruppe"],
               "lovskift": [[s.dato, s.tekst] for s in lovhistorik.skift_for_gruppe(typ, key)],
               "best": sorted({bi[k] for k in p["vedr"] or [] if k in bi}),
               "emner": sorted({k[5:] for k in p["vedr"] or [] if k.startswith("emne:")}),
               "udsagn": udsagn,
               "ov": sorted([[pi[q], round(s or 0, 3), bool(d)] for q, s, d in p["ov"] if q in pi],
                            key=lambda x: -x[1]),
               # manuel kvalitetskontrol: {vurdering, dato, begrundelse, rettet: [felter]}
               "qa": json.loads(p["qa"]) if p.get("qa") else None}
        p_sp[spand(p["id"], SPANDE["p"])][j] = {k: v for k, v in det.items() if v not in (None, [], "")}
        fuld_p.append(_RS_REF.sub("", " ".join(filter(None, [p["gp"], p["udv"], " ".join(det["emner"])]))))

    # --- bestemmelser
    b_sp: dict[int, dict[int, Any]] = defaultdict(dict)
    for j, r in enumerate(best):
        hj = set(r["hj"])
        afgs = sorted({ai[a] for a in set(r["henv"]) | hj if a in ai}, key=lambda k: (indeks["afg"][k][2] or "", k))
        fam = lovhistorik.familie_for(r["key"])
        skift = fam.skift if fam else lovhistorik.skift_for_gruppe("bestemmelse", r["key"])
        det = {"retsakt": r["retsakt"], "afg": [[k, 1 if afg[k]["id"] in hj else 0] for k in afgs],
               "pl": sorted({pi[x] for x in r["pl"] if x in pi}),
               "lovskift": [[s.dato, s.tekst] for s in skift]}
        if fam:
            det["familie"] = fam.navn
        b_sp[spand(r["key"], SPANDE["b"])][j] = det
    return {"indeks": indeks, "a": a_sp, "p": p_sp, "b": b_sp, "fuld": {"afg": fuld_a, "pl": fuld_p}}


def hent_rader() -> dict[str, list[dict[str, Any]]]:
    return {"afg": db.read(_AFG), "best": db.read(_BEST), "rs": db.read(_RS), "cit": db.read(_CIT),
            "ref": db.read(_REF), "pl": db.read(_PL)}


def _js(navn: str, data: Any) -> str:
    return f"MFKN.data({json.dumps(navn)},{json.dumps(data, ensure_ascii=False, separators=(',', ':'))});\n"


def skriv(model: dict[str, Any], ud: Path) -> dict[str, Any]:
    """Skriv siden (statiske filer + data) til `ud`. Gamle datafiler fjernes først."""
    ud = Path(ud)
    if (ud / "data").exists():
        shutil.rmtree(ud / "data")
    (ud / "data").mkdir(parents=True)
    for f in STATIC.iterdir():
        if f.is_file():
            shutil.copy2(f, ud / f.name)
        elif f.is_dir() and not f.name.startswith(("_", ".")):  # evt. undermapper med statiske filer
            shutil.copytree(f, ud / f.name, dirs_exist_ok=True)
    stoerrelse = 0
    filer = 1
    (ud / "data" / "indeks.js").write_text(_js("indeks", model["indeks"]), encoding="utf-8")
    stoerrelse += (ud / "data" / "indeks.js").stat().st_size
    for typ in ("a", "p", "b"):
        (ud / "data" / typ).mkdir()
        for n in range(SPANDE[typ]):
            f = ud / "data" / typ / f"{n:02d}.js"
            f.write_text(_js(f"{typ}/{n:02d}", {str(k): v for k, v in sorted(model[typ].get(n, {}).items())}),
                         encoding="utf-8")
            stoerrelse += f.stat().st_size
            filer += 1
    if "t" in model:  # nævnets begrundelse, komprimeret
        (ud / "data" / "t").mkdir()
        for n in range(SPANDE["a"]):
            f = ud / "data" / "t" / f"{n:02d}.js"
            f.write_text(_js(f"t/{n:02d}", begrundelse.pak(model["t"].get(n, {}))), encoding="utf-8")
            stoerrelse += f.stat().st_size
            filer += 1
    for navn, noegle in (("fuldtekst", "fuld"), ("naboer", "naboer")):  # hentes først, når de bruges
        if noegle in model:
            f = ud / "data" / f"{navn}.js"
            f.write_text(_js(navn, model[noegle]), encoding="utf-8")
            stoerrelse += f.stat().st_size
            filer += 1
    ix = model["indeks"]
    return {"mappe": str(ud), "afgoerelser": len(ix["afg"]), "praksislinjer": len(ix["pl"]),
            "bestemmelser": len(ix["best"]), "eksterne_sager": len(ix["ekstern"]), "datafiler": filer,
            "mb": round(stoerrelse / 1e6, 1)}


def eksporter(ud: Path) -> dict[str, Any]:
    t0 = time.time()
    model = byg(hent_rader())
    try:
        from . import naboer
        model["naboer"] = naboer.hent_og_beregn([r[0] for r in model["indeks"]["afg"]], [r[0] for r in model["indeks"]["pl"]])
    except Exception as e:  # siden virker også uden (så falder Spørg tilbage til ordsøgning)
        log.warning("semantiske naboer kunne ikke beregnes: %s", e)
    try:
        model["t"] = begrundelse.byg([(r[0], r[8]) for r in model["indeks"]["afg"]])
    except Exception as e:  # siden virker også uden
        log.warning("begrundelser kunne ikke bygges: %s", e)
    stats = skriv(model, ud)
    stats["sekunder"] = round(time.time() - t0, 1)
    return stats
