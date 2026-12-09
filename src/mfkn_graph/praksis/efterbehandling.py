"""Deterministisk efterbehandling af praksislinjerne i grafen (ingen API-kald).

1. Aktualitet: `lovskift_efter` genberegnes ud fra lovhistorikken (lovfamiliens skift, for bestemmelsesgrupper
   retsaktens skift i RETSAKT_SKIFT), og `aktualitet_advarsler` sættes (lovskift efter seneste bekræftelse, praksis
   der ikke er bekræftet i over 10 år). Modellens egen `aktualitet` røres ikke.
2. Overlap: trin 2 kører gruppe for gruppe, så den samme regel kan blive til flere praksislinjer i forskellige grupper
   (fx under hver sin bestemmelse). Linjer, der ligner hinanden semantisk og bygger på de samme afgørelser, får en
   `OVERLAPPER_MED`-relation; de stærkeste overlap samles om én hovedlinje (stjerne, ingen kædning), og de øvrige
   får `dublet_af`. Søgeværktøjerne folder dubletter ind under hovedlinjen.

Kører til sidst i `load-praksis` og alene med `mfkn-graph praksis-efterbehandling`.
"""
from __future__ import annotations

import logging
import re
from typing import Any

from . import lovhistorik

log = logging.getLogger(__name__)

METODE = "overlap/v2"
# Overlap: cosinus mellem praksislinjernes embeddings, og fælles grundlag (retsspørgsmål eller afgørelser).
OVERLAP_COS = 0.93  # semantisk næsten ens, også uden fælles afgørelser
OVERLAP_COS_MED_GRUNDLAG = 0.90  # ... eller ens nok og med fælles grundlag
DUBLET_COS = 0.95
DUBLET_COS_MED_GRUNDLAG = 0.94
FAELLES_ANDEL = 0.5  # fælles afgørelser / den mindste linjes afgørelser
# v2: samme regel beskrevet i flere grupper (fx under vvm-bekendtgørelsens § 3, bilag 2 og bilag 3, eller
# genoptagelse under hver bestemmelse) ligger ofte under 0,94 i cosinus. To ekstra veje til dublet:
SAMME_AFG_COS = 0.88  # ... næsten de samme afgørelser (andel >= SAMME_AFG_ANDEL, mindst 2 fælles)
SAMME_AFG_ANDEL = 0.8
SAMME_TITEL_COS = 0.85  # ... eller samme titel (normaliseret)
KANDIDAT_COS = min(OVERLAP_COS_MED_GRUNDLAG, SAMME_AFG_COS, SAMME_TITEL_COS)
_STYRKE = {"fast_praksis": 0, "begyndende": 1, "uklar_modstridende": 2, "enkeltstaaende": 3}

_KLYNGE = re.compile(r"\s+\(klynge \d+/\d+\)$")


def gruppe_fra_navn(navn: str | None) -> tuple[str | None, str | None]:
    """'familie:miljoevurdering – Miljøvurdering (...) (klynge 3/42)' -> ('familie', 'miljoevurdering');
    'bestemmelse:planloven § 35 (klynge 1/2)' -> ('bestemmelse', 'planloven § 35'); 'emne:Støj' -> ('emne', 'Støj')."""
    if not navn or ":" not in navn:
        return None, None
    typ, rest = navn.split(":", 1)
    rest = _KLYNGE.sub("", rest)
    if typ == "familie":
        rest = rest.split(" – ", 1)[0]
    return typ, rest


def aktualitet(linjer: list[dict[str, Any]], idag: str | None = None) -> list[dict[str, Any]]:
    """[{id, gruppe_navn, senest_bekraeftet}] -> [{id, lovskift_efter, aktualitet_advarsler}]"""
    ud = []
    for p in linjer:
        typ, key = gruppe_fra_navn(p.get("gruppe_navn"))
        senest = str(p.get("senest_bekraeftet") or "")[:10] or None
        efter = [s for s in lovhistorik.skift_for_gruppe(typ, key) if senest and s.dato > senest]
        ud.append({"id": p["id"], "lovskift_efter": [f"{s.dato}: {s.tekst}" for s in efter],
                   "aktualitet_advarsler": lovhistorik.aktualitet_advarsler(typ, key, senest, idag)})
    return ud


def _norm_titel(t: str | None) -> str:
    return re.sub(r"[^\wæøå§]+", " ", (t or "").lower()).strip()


def _saerlig_dublet(cos: float, faelles_afg: int, andel: float, samme_titel: bool) -> bool:
    return ((cos >= SAMME_AFG_COS and faelles_afg >= 2 and andel >= SAMME_AFG_ANDEL)
            or (samme_titel and cos >= SAMME_TITEL_COS))


def _er_overlap(cos: float, faelles_rs: int, andel: float, faelles_afg: int = 0, samme_titel: bool = False) -> bool:
    grundlag = faelles_rs > 0 or andel >= FAELLES_ANDEL
    return (cos >= OVERLAP_COS or (cos >= OVERLAP_COS_MED_GRUNDLAG and grundlag)
            or _saerlig_dublet(cos, faelles_afg, andel, samme_titel))


def _er_dublet(cos: float, faelles_rs: int, andel: float, faelles_afg: int = 0, samme_titel: bool = False) -> bool:
    grundlag = faelles_rs > 0 or andel >= FAELLES_ANDEL
    return (cos >= DUBLET_COS or (cos >= DUBLET_COS_MED_GRUNDLAG and grundlag)
            or _saerlig_dublet(cos, faelles_afg, andel, samme_titel))


def overlap(linjer: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], dict[str, str]]:
    """[{id, embedding, afg:[...], rs:[...], styrke, antal_afgoerelser, titel}] -> (par, dublet_af).

    par: [{a, b, score, faelles_afgoerelser, faelles_rs, dublet}] (a < b); dublet_af: {linje-id: hovedlinje-id}.
    Hovedlinjen er den stærkeste (styrke, antal afgørelser, id); hver hovedlinje samler kun sine egne direkte
    dublet-naboer, så en kæde af parvise ligheder ikke smelter forskellige regler sammen."""
    import numpy as np

    linjer = [x for x in linjer if x.get("embedding") is not None]
    if len(linjer) < 2:
        return [], {}
    E = np.asarray([x["embedding"] for x in linjer], dtype="float32")
    E /= np.maximum(np.linalg.norm(E, axis=1, keepdims=True), 1e-9)
    S = E @ E.T
    afg = [set(x.get("afg") or ()) for x in linjer]
    rs = [set(x.get("rs") or ()) for x in linjer]
    tit = [_norm_titel(x.get("titel")) for x in linjer]
    par = []
    naboer: dict[int, set[int]] = {}
    for i, j in np.argwhere(np.triu(S >= KANDIDAT_COS, k=1)):
        i, j = int(i), int(j)
        cos = float(S[i, j])
        fa = len(afg[i] & afg[j])
        andel = fa / max(1, min(len(afg[i]), len(afg[j])))
        fr = len(rs[i] & rs[j])
        st = bool(tit[i]) and tit[i] == tit[j]
        if not _er_overlap(cos, fr, andel, fa, st):
            continue
        dub = _er_dublet(cos, fr, andel, fa, st)
        a, b = sorted((linjer[i]["id"], linjer[j]["id"]))
        par.append({"a": a, "b": b, "score": round(cos, 4), "faelles_afgoerelser": fa, "faelles_rs": fr,
                    "dublet": dub})
        if dub:
            naboer.setdefault(i, set()).add(j)
            naboer.setdefault(j, set()).add(i)
    orden = sorted(naboer, key=lambda i: (_STYRKE.get(linjer[i].get("styrke"), 9),
                                          -(linjer[i].get("antal_afgoerelser") or 0), linjer[i]["id"]))
    dublet_af: dict[str, str] = {}
    tildelt: set[int] = set()
    for i in orden:
        if i in tildelt:
            continue
        tildelt.add(i)
        for j in sorted(naboer[i]):
            if j not in tildelt:
                tildelt.add(j)
                dublet_af[linjer[j]["id"]] = linjer[i]["id"]
    return sorted(par, key=lambda p: (p["a"], p["b"])), dublet_af


_HENT = """
MATCH (p:Praksislinje)
OPTIONAL MATCH (p)-[:BASERET_PAA]->(r:Retsspoergsmaal)
OPTIONAL MATCH (r)-[:I_AFGOERELSE]->(a:Afgoerelse)
RETURN p.id AS id, p.titel AS titel, p.gruppe_navn AS gruppe_navn, toString(p.senest_bekraeftet) AS senest_bekraeftet,
       p.styrke AS styrke, p.antal_afgoerelser AS antal_afgoerelser, p.embedding AS embedding,
       collect(DISTINCT r.id) AS rs, collect(DISTINCT a.id) AS afg"""


def koer(session, idag: str | None = None) -> dict[str, Any]:
    """Efterbehandl alle praksislinjer i grafen (session: neo4j-session med skriveadgang). -> tællere."""
    linjer = [dict(r) for r in session.run(_HENT)]
    akt = aktualitet(linjer, idag)
    par, dublet_af = overlap(linjer)
    session.run("UNWIND $rows AS row MATCH (p:Praksislinje {id: row.id}) "
                "SET p.lovskift_efter = row.lovskift_efter, p.aktualitet_advarsler = row.aktualitet_advarsler, "
                "p.dublet_af = null", rows=akt).consume()
    session.run("MATCH (:Praksislinje)-[o:OVERLAPPER_MED]->(:Praksislinje) DELETE o").consume()
    for i in range(0, len(par), 2000):
        session.run("UNWIND $rows AS row MATCH (a:Praksislinje {id: row.a}), (b:Praksislinje {id: row.b}) "
                    "MERGE (a)-[o:OVERLAPPER_MED]->(b) SET o.score = row.score, "
                    "o.faelles_afgoerelser = row.faelles_afgoerelser, o.faelles_rs = row.faelles_rs, "
                    "o.dublet = row.dublet, o.metode = $m", rows=par[i:i + 2000], m=METODE).consume()
    session.run("UNWIND $rows AS row MATCH (p:Praksislinje {id: row.id}) SET p.dublet_af = row.hoved",
                rows=[{"id": k, "hoved": v} for k, v in dublet_af.items()]).consume()
    stats = {"praksislinjer": len(linjer), "med_lovskift_efter": sum(1 for x in akt if x["lovskift_efter"]),
             "med_aktualitet_advarsel": sum(1 for x in akt if x["aktualitet_advarsler"]),
             "overlap_par": len(par), "dublet_par": sum(p["dublet"] for p in par), "dubletter": len(dublet_af),
             "hovedlinjer_med_dubletter": len(set(dublet_af.values()))}
    log.info("efterbehandling af praksislinjer: %s", stats)
    return stats


def koer_db(uri: str | None = None, user: str | None = None, password: str | None = None,
            database: str | None = None, idag: str | None = None) -> dict[str, Any]:
    from neo4j import GraphDatabase

    from .. import config

    drv = GraphDatabase.driver(uri or config.NEO4J_URI, auth=(user or config.NEO4J_USER, password or config.NEO4J_PASSWORD))
    with drv, drv.session(database=database or config.NEO4J_DATABASE) as s:
        return koer(s, idag)
