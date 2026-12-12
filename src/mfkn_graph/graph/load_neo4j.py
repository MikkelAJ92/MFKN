"""Load `Extraction`-objekter ind i Neo4j (DESIGN §4, §7).

Opbygningen er delt i to:

1. `build_graph(extractions)` omsætter extractions til en ren-Python grafrepræsentation
   (`GraphData`: noder pr. label og relationer pr. type), inkl. dedublering og opløsning af
   afgørelsesreferencer via jnr. Den bruges også af `export_csv`.
2. `load(...)` skriver `GraphData` til Neo4j med `UNWIND $rows ... MERGE` i batches.

Alt er idempotent: noder `MERGE`s på nøgle, relationer på `(a)-[:TYPE]->(b)`, og properties `SET`s.
"""
from __future__ import annotations

import json
import re
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Any, Iterable, Iterator

from .. import config
from ..models import Extraction, bestemmelse_key

SCHEMA_FILE = Path(__file__).with_name("schema.cypher")

# Nøgleproperty pr. label.
NODE_KEYS: dict[str, str] = {
    "Afgoerelse": "id",
    "Lovomraade": "id",
    "Retsakt": "key",
    "RetsaktUdgave": "key",
    "Bestemmelse": "key",
    "Myndighed": "key",
    "Kommune": "navn",
    "Udfald": "navn",
    "Emne": "navn",
    "Dom": "key",
    "ReferenceAfgoerelse": "key",
    "Omraade": "key",
}

# Property-typer pr. label (bruges af CSV-eksporten; loaderen konverterer date/datetime i Cypher).
# Typer: string, int, boolean, date, datetime, string[]
NODE_PROPS: dict[str, list[tuple[str, str]]] = {
    "Afgoerelse": [
        ("id", "string"), ("titel", "string"), ("dato", "date"), ("publiceret", "datetime"),
        ("aar", "int"), ("jnr", "string[]"), ("url", "string"), ("udsteder", "string"),
        ("udsteder_kode", "string"), ("resume", "string"), ("tekst", "string"),
        ("er_naevnsafgoerelse", "boolean"), ("indbragt_for_domstol", "boolean"),
        ("er_principafgoerelse", "boolean"), ("klagegebyr_tilbagebetales", "boolean"),
        ("afgjort_af", "string"), ("har_bilag", "boolean"),
    ],
    "Lovomraade": [("id", "string"), ("navn", "string")],
    "Retsakt": [("key", "string"), ("navn", "string"), ("type", "string"), ("forkortelse", "string")],
    "RetsaktUdgave": [
        ("key", "string"), ("type", "string"), ("nummer", "string"), ("dato", "date"), ("titel", "string"),
    ],
    "Bestemmelse": [("key", "string"), ("retsakt_key", "string"), ("paragraf", "string"), ("label", "string")],
    "Myndighed": [("key", "string"), ("navn", "string"), ("type", "string")],
    "Kommune": [("navn", "string")],
    "Udfald": [("navn", "string"), ("medhold_for_klager", "boolean"), ("kategori", "string")],
    "Emne": [("navn", "string"), ("kategori", "string")],
    "Dom": [
        ("key", "string"), ("domstol", "string"), ("sagsnr", "string"), ("dato", "date"),
        ("navn", "string"), ("ufr", "string"),
    ],
    "ReferenceAfgoerelse": [
        ("key", "string"), ("jnr", "string"), ("dato", "date"), ("udsteder", "string"), ("raw", "string"),
    ],
    "Omraade": [("key", "string"), ("type", "string"), ("nr", "string"), ("navn", "string")],
}

# Relationstyper: (type, fra-label, til-label) -> [(property, type)]  ("metode" tilføjes altid)
REL_PROPS: dict[tuple[str, str, str], list[tuple[str, str]]] = {
    ("I_LOVOMRAADE", "Afgoerelse", "Lovomraade"): [],
    ("HOVEDRETSAKT", "Lovomraade", "Retsakt"): [],
    ("HAR_HJEMMEL", "Afgoerelse", "Bestemmelse"): [("stk", "string[]"), ("nr", "string[]"), ("raw", "string")],
    ("HENVISER_TIL", "Afgoerelse", "Bestemmelse"): [("antal", "int"), ("stk", "string[]"), ("uddrag", "string")],
    ("HENVISER_TIL_RETSAKT", "Afgoerelse", "Retsakt"): [("antal", "int")],
    ("ANVENDER_UDGAVE", "Afgoerelse", "RetsaktUdgave"): [("fodnote", "int")],
    ("DEL_AF", "Bestemmelse", "Retsakt"): [],
    ("UDGAVE_AF", "RetsaktUdgave", "Retsakt"): [],
    ("AFLOEST_AF", "Retsakt", "Retsakt"): [("aar", "int")],
    ("PAAKLAGET_AFGOERELSE_FRA", "Afgoerelse", "Myndighed"): [
        ("dato", "date"), ("datoer", "string[]"), ("emne", "string"), ("emner", "string[]"), ("antal", "int"),
    ],
    ("I_KOMMUNE", "Afgoerelse", "Kommune"): [],
    ("ER_KOMMUNE", "Myndighed", "Kommune"): [],
    ("HAR_UDFALD", "Afgoerelse", "Udfald"): [("raw", "string")],
    ("HAR_EMNE", "Afgoerelse", "Emne"): [("kilde", "string")],
    ("CITERER_DOM", "Afgoerelse", "Dom"): [("praemis", "string"), ("uddrag", "string")],
    ("CITERER_AFGOERELSE", "Afgoerelse", "Afgoerelse"): [("raw", "string"), ("uddrag", "string")],
    ("CITERER_AFGOERELSE", "Afgoerelse", "ReferenceAfgoerelse"): [("raw", "string"), ("uddrag", "string")],
    ("VEDROERER_OMRAADE", "Afgoerelse", "Omraade"): [("uddrag", "string")],
    ("DEL_AF_OMRAADE", "Omraade", "Omraade"): [],
}

# ---------------------------------------------------------------------------
# Udfald -> (medhold_for_klager, kategori) og Emne -> kategori

_FALLBACK_UDFALD: dict[str, tuple[bool | None, str]] = {
    "Stadfæstelse": (False, "realitet"),
    "Stadfæstelse med ændring": (True, "realitet"),
    "Ændring": (True, "realitet"),
    "Ophævelse": (True, "realitet"),
    "Ophævelse og hjemvisning": (True, "realitet"),
    "Hjemvisning": (True, "realitet"),
    "Medhold": (True, "realitet"),
    "Ikke medhold": (False, "realitet"),
    "Delvist medhold": (True, "realitet"),
    "Afvisning": (None, "formalitet"),
    "Afslag på opsættende virkning": (None, "processuel"),
    "Opsættende virkning tillagt": (None, "processuel"),
    "Afslag på genoptagelse": (None, "processuel"),
    "Genoptagelse": (None, "processuel"),
    "Nægtelse": (None, "formalitet"),
    "Ugyldighed": (True, "realitet"),
    "Sagen henlagt/bortfaldet": (None, "processuel"),
    "Andet": (None, "andet"),
}


def _udfald_info() -> dict[str, tuple[bool | None, str]]:
    """Mapping udfald-navn -> (medhold_for_klager, kategori). Bruger vocab.UDFALD som sandhedskilde."""
    mapping = dict(_FALLBACK_UDFALD)
    try:
        from ..extract import vocab

        for u in getattr(vocab, "UDFALD", ()):
            mapping[u.navn] = (u.medhold_for_klager, getattr(u, "kategori", "realitet"))
    except Exception:
        pass
    return mapping


def _emne_kategori() -> dict[str, str]:
    try:
        from ..extract import vocab

        return {e.navn: e.kategori for e in getattr(vocab, "EMNER", ())}
    except Exception:
        return {}


# ---------------------------------------------------------------------------
# Hjælpere


def _iso_date(s: str | None) -> str | None:
    if not s:
        return None
    try:
        return date.fromisoformat(s[:10]).isoformat()
    except ValueError:
        return None


def _iso_datetime(s: str | None) -> str | None:
    if not s:
        return None
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00")).isoformat()
    except ValueError:
        d = _iso_date(s)
        return d + "T00:00:00" if d else None


def _uniq(xs: Iterable[Any]) -> list[Any]:
    seen: set = set()
    out = []
    for x in xs:
        if x is None or x in seen:
            continue
        seen.add(x)
        out.append(x)
    return out


def _split_parts(vals: Iterable[Any]) -> list[str]:
    """Splittter komma-/semikolon-separerede stk./nr.-strenge (eller lister) til ren liste af unikke strenge."""
    parts: list[str] = []
    for v in vals:
        if v is None:
            continue
        items = v if isinstance(v, (list, tuple)) else re.split(r"[,;]", str(v))
        for item in items:
            s = str(item).strip()
            if s:
                parts.append(s)
    return _uniq(parts)


def _strip_kommune(navn: str) -> str:
    return re.sub(r"\s+Kommune$", "", navn.strip(), flags=re.IGNORECASE)


@dataclass
class GraphData:
    nodes: dict[str, dict[str, dict[str, Any]]] = field(default_factory=lambda: defaultdict(dict))
    # (type, fra-label, til-label) -> {(fra-nøgle, til-nøgle): props}
    rels: dict[tuple[str, str, str], dict[tuple[str, str], dict[str, Any]]] = field(
        default_factory=lambda: defaultdict(dict)
    )

    def node(self, _label: str, _key: str, /, **props: Any) -> None:
        """Opret/flet node; eksisterende ikke-None værdier bevares, nye udfylder None."""
        label, key = _label, _key
        cur = self.nodes[label].get(key)
        if cur is None:
            self.nodes[label][key] = {NODE_KEYS[label]: key, **props}
        else:
            for k, v in props.items():
                if cur.get(k) is None and v is not None:
                    cur[k] = v

    def rel(self, typ: str, a_label: str, a: str, b_label: str, b: str, /, **props: Any) -> None:
        d = self.rels[(typ, a_label, b_label)]
        cur = d.get((a, b))
        if cur is None:
            d[(a, b)] = dict(props)
        else:
            for k, v in props.items():
                if cur.get(k) is None and v is not None:
                    cur[k] = v


def _resolve_kommune(navn: str) -> str | None:
    """'Københavns Kommune' → 'København'; 'Bornholms Regionskommune' → 'Bornholm'; ukendt/nedlagt → None."""
    try:
        from ..extract.authority import resolve_kommune
    except ImportError:  # pragma: no cover
        return _strip_kommune(navn)
    if "regionskommune" in navn.lower():
        return "Bornholm"
    return resolve_kommune(_strip_kommune(navn) or "")


def build_graph(extractions: Iterable[Extraction]) -> GraphData:
    from ..extract import law_vocab, vocab

    exs = list(extractions)
    g = GraphData()
    udfald_map = _udfald_info()
    emne_kat = _emne_kategori()

    # jnr -> afgørelse-id'er over hele korpus (til opløsning af citater)
    jnr_to_ids: dict[str, list[str]] = defaultdict(list)
    for ex in exs:
        for j in ex.afgoerelse.jnr or []:
            if ex.afgoerelse.id not in jnr_to_ids[j]:
                jnr_to_ids[j].append(ex.afgoerelse.id)

    def ensure_retsakt(key: str | None, navn: str | None = None, typ: str | None = None) -> None:
        if not key:
            return
        g.node(
            "Retsakt", key,
            navn=navn or law_vocab.pretty_navn(key),
            type=typ or law_vocab.type_for_key(key),
            forkortelse=law_vocab.forkortelse_for_key(key),
        )

    for ex in exs:
        a = ex.afgoerelse
        m = ex.metode
        d = _iso_date(a.dato)
        g.node(
            "Afgoerelse", a.id,
            titel=a.titel, dato=d, publiceret=_iso_datetime(a.publiceret),
            aar=int(d[:4]) if d else None, jnr=_uniq(a.jnr or []), url=a.url, udsteder=a.udsteder,
            udsteder_kode=a.udsteder_kode or vocab.normalize_udsteder(a.udsteder),
            resume=a.resume, tekst=a.tekst, er_naevnsafgoerelse=a.er_naevnsafgoerelse,
            indbragt_for_domstol=a.indbragt_for_domstol, er_principafgoerelse=a.er_principafgoerelse,
            klagegebyr_tilbagebetales=a.klagegebyr_tilbagebetales, afgjort_af=a.afgjort_af,
            har_bilag=bool(a.har_bilag),
        )

        for lo in a.lovomraader:
            g.node("Lovomraade", lo.id, navn=lo.navn)
            g.rel("I_LOVOMRAADE", "Afgoerelse", a.id, "Lovomraade", lo.id, metode=m)
            for rk in law_vocab.LOVOMRAADE_HOVEDRETSAKT.get(lo.navn, ()):
                ensure_retsakt(rk)
                g.rel("HOVEDRETSAKT", "Lovomraade", lo.id, "Retsakt", rk, metode=m)

        # Retsakter (kendt navn/type vinder over stubs)
        for r in ex.retsakter:
            ensure_retsakt(r.key, r.navn, r.type)
            g.rel("HENVISER_TIL_RETSAKT", "Afgoerelse", a.id, "Retsakt", r.key, antal=r.antal, metode=m)

        # Bestemmelser: hjemmel (stk og nr som string[] ligesom HENVISER_TIL)
        hj: dict[str, dict[str, list]] = {}
        for h in ex.hjemmel:
            bk = bestemmelse_key(h.retsakt_key, h.paragraf)
            g.node("Bestemmelse", bk, retsakt_key=h.retsakt_key, paragraf=h.paragraf, label=bk)
            ensure_retsakt(h.retsakt_key)
            g.rel("DEL_AF", "Bestemmelse", bk, "Retsakt", h.retsakt_key, metode=m)
            e = hj.setdefault(bk, {"stk": [], "nr": [], "raw": []})
            e["stk"].append(h.stk)
            e["nr"].append(h.nr)
            e["raw"].append(h.raw)
        for bk, e in hj.items():
            g.rel(
                "HAR_HJEMMEL", "Afgoerelse", a.id, "Bestemmelse", bk,
                stk=_split_parts(e["stk"]), nr=_split_parts(e["nr"]),
                raw="; ".join(_uniq(e["raw"])) or None, metode=m,
            )

        # Bestemmelser: henvisninger i teksten (aggregeret pr. bestemmelse)
        hv: dict[str, dict[str, Any]] = {}
        for b in ex.bestemmelser:
            bk = bestemmelse_key(b.retsakt_key, b.paragraf)
            g.node("Bestemmelse", bk, retsakt_key=b.retsakt_key, paragraf=b.paragraf, label=bk)
            ensure_retsakt(b.retsakt_key)
            g.rel("DEL_AF", "Bestemmelse", bk, "Retsakt", b.retsakt_key, metode=m)
            e = hv.setdefault(bk, {"antal": 0, "stk": [], "uddrag": b.uddrag})
            e["antal"] += b.antal
            e["stk"].extend(b.stk or [])
        for bk, e in hv.items():
            g.rel(
                "HENVISER_TIL", "Afgoerelse", a.id, "Bestemmelse", bk,
                antal=e["antal"], stk=_uniq(e["stk"]), uddrag=e["uddrag"], metode=m,
            )

        for u in ex.udgaver:
            g.node("RetsaktUdgave", u.key, type=u.type, nummer=u.nummer, dato=_iso_date(u.dato), titel=u.titel)
            g.rel("ANVENDER_UDGAVE", "Afgoerelse", a.id, "RetsaktUdgave", u.key, fodnote=u.fodnote, metode=m)
            if u.retsakt_key:
                ensure_retsakt(u.retsakt_key)
                g.rel("UDGAVE_AF", "RetsaktUdgave", u.key, "Retsakt", u.retsakt_key, metode=m)

        # Påklagede afgørelser aggregeres pr. myndighed så flere påklagede afgørelser fra samme myndighed bevares
        pk_by_myn: dict[str, dict[str, Any]] = {}
        for p in ex.paaklagede:
            my = p.myndighed
            g.node("Myndighed", my.key, navn=my.navn, type=my.type)
            entry = pk_by_myn.setdefault(my.key, {"datoer": [], "emner": [], "antal": 0})
            entry["antal"] += 1
            pd = _iso_date(p.dato)
            if pd:
                entry["datoer"].append(pd)
            if p.emne:
                entry["emner"].append(p.emne)
            if my.type == "kommune":
                # kun nuværende kommuner (98); nedlagte kommuner beholdes som Myndighed uden Kommune-kant
                kn = _resolve_kommune(my.navn)
                if kn:
                    g.node("Kommune", kn)
                    g.rel("ER_KOMMUNE", "Myndighed", my.key, "Kommune", kn, metode=m)
        for mkey, entry in pk_by_myn.items():
            datoer = _uniq(entry["datoer"])
            emner = _uniq(entry["emner"])
            g.rel(
                "PAAKLAGET_AFGOERELSE_FRA", "Afgoerelse", a.id, "Myndighed", mkey,
                dato=datoer[0] if datoer else None, datoer=datoer,
                emne=emner[0] if emner else None, emner=emner,
                antal=entry["antal"], metode=m,
            )

        for k in ex.kommuner:
            kn = _strip_kommune(k)
            if kn:
                g.node("Kommune", kn)
                g.rel("I_KOMMUNE", "Afgoerelse", a.id, "Kommune", kn, metode=m)

        for u in ex.udfald:
            medhold, kat = udfald_map.get(u.navn, (None, "andet"))
            g.node("Udfald", u.navn, medhold_for_klager=medhold, kategori=kat)
            g.rel("HAR_UDFALD", "Afgoerelse", a.id, "Udfald", u.navn, raw=u.raw, metode=m)

        for e in sorted(ex.emner, key=lambda e: e.kilde != "titel"):  # titel først
            g.node("Emne", e.navn, kategori=emne_kat.get(e.navn))
            g.rel("HAR_EMNE", "Afgoerelse", a.id, "Emne", e.navn, kilde=e.kilde, metode=m)

        for dm in ex.domme:
            g.node(
                "Dom", dm.key, domstol=dm.domstol, sagsnr=dm.sagsnr, dato=_iso_date(dm.dato),
                navn=dm.navn, ufr=dm.ufr,
            )
            g.rel("CITERER_DOM", "Afgoerelse", a.id, "Dom", dm.key, praemis=dm.praemis, uddrag=dm.uddrag, metode=m)

        for o in ex.omraader:
            g.node("Omraade", o.key, type=o.type, nr=o.nr, navn=o.navn)
            g.rel("VEDROERER_OMRAADE", "Afgoerelse", a.id, "Omraade", o.key, uddrag=o.uddrag, metode=m)
            for parent_key in getattr(o, "del_af", None) or []:
                if ":" in parent_key:
                    ptyp, pnr = parent_key.split(":", 1)
                    g.node("Omraade", parent_key, type=ptyp, nr=pnr, navn=None)
                    g.rel("DEL_AF_OMRAADE", "Omraade", o.key, "Omraade", parent_key, metode=m)

        # Afgørelsesreferencer: opløs via jnr, ellers ReferenceAfgoerelse
        for r in ex.afgoerelsesreferencer:
            if r.jnr and r.jnr in jnr_to_ids:
                targets = [t for t in jnr_to_ids[r.jnr] if t != a.id]
                if not targets:
                    continue  # selv-citat
                for t in targets:
                    g.rel(
                        "CITERER_AFGOERELSE", "Afgoerelse", a.id, "Afgoerelse", t,
                        raw=r.raw, uddrag=r.uddrag, metode=m,
                    )
            else:
                if r.jnr and r.jnr in (a.jnr or []):
                    continue
                g.node(
                    "ReferenceAfgoerelse", r.key, jnr=r.jnr, dato=_iso_date(r.dato),
                    udsteder=r.udsteder, raw=r.raw,
                )
                g.rel(
                    "CITERER_AFGOERELSE", "Afgoerelse", a.id, "ReferenceAfgoerelse", r.key,
                    raw=r.raw, uddrag=r.uddrag, metode=m,
                )

    # Historiske afløsninger mellem abstrakte retsakter (kun når begge findes i grafen)
    for old_k, new_k, aar in law_vocab.RETSAKT_AFLOEST_AF:
        if old_k in g.nodes["Retsakt"] and new_k in g.nodes["Retsakt"]:
            g.rel("AFLOEST_AF", "Retsakt", old_k, "Retsakt", new_k, aar=aar, metode=config.METODE)

    return g


# ---------------------------------------------------------------------------
# Neo4j-skrivning

# Delte opslagsnoder hvor eksisterende ikke-null felter i DB ikke må overskrives med null ved inkrementel load
_COALESCE_LABELS = {"Retsakt", "RetsaktUdgave", "Myndighed", "Dom", "ReferenceAfgoerelse", "Omraade"}


def _chunks(rows: list, n: int) -> Iterator[list]:
    for i in range(0, len(rows), n):
        yield rows[i : i + n]


def _node_query(label: str) -> str:
    key = NODE_KEYS[label]
    preserve = label in _COALESCE_LABELS
    assigns: list[str] = []
    for p, t in NODE_PROPS[label]:
        if p == key:
            continue
        if t == "date":
            val = f"CASE WHEN r.{p} IS NULL THEN {'n.' + p if preserve else 'null'} ELSE date(r.{p}) END"
        elif t == "datetime":
            val = f"CASE WHEN r.{p} IS NULL THEN {'n.' + p if preserve else 'null'} ELSE datetime(r.{p}) END"
        elif preserve:
            val = f"coalesce(r.{p}, n.{p})"
        else:
            val = f"r.{p}"
        assigns.append(f"n.{p} = {val}")
    if not assigns:
        return f"UNWIND $rows AS r MERGE (n:{label} {{{key}: r.{key}}})"
    return f"UNWIND $rows AS r MERGE (n:{label} {{{key}: r.{key}}}) SET " + ", ".join(assigns)


def _rel_query(typ: str, a_label: str, b_label: str) -> str:
    ka, kb = NODE_KEYS[a_label], NODE_KEYS[b_label]
    q = (
        f"UNWIND $rows AS r MATCH (a:{a_label} {{{ka}: r.a}}) MATCH (b:{b_label} {{{kb}: r.b}}) "
        f"MERGE (a)-[x:{typ}]->(b) SET x += r.p"
    )
    for p, t in REL_PROPS[(typ, a_label, b_label)]:
        if t == "date":
            q += f", x.{p} = CASE WHEN r.p.{p} IS NULL THEN null ELSE date(r.p.{p}) END"
    return q


#: Relationstyper fra Afgoerelse som load selv producerer (KLAGET_AF m.fl. fra praksislaget er ikke med)
AFG_REL_TYPER: tuple[str, ...] = tuple(sorted({t for t, a, _ in REL_PROPS if a == "Afgoerelse"}))
_SLET_REGEX_Q = (
    "UNWIND $rows AS id MATCH (a:Afgoerelse {id: id})-[r]->() "
    "WHERE type(r) IN $typer AND r.metode STARTS WITH 'regex/' DELETE r"
)


def _slet_regex_relationer(session, afg_ids: list[str], batch_size: int) -> None:
    for chunk in _chunks(afg_ids, batch_size):
        session.execute_write(lambda tx, c=chunk: tx.run(_SLET_REGEX_Q, rows=c, typer=list(AFG_REL_TYPER)).consume())


def _run_batches(session, query: str, rows: list, batch_size: int) -> None:
    for chunk in _chunks(rows, batch_size):
        session.execute_write(lambda tx, c=chunk: tx.run(query, rows=c).consume())


def schema_statements() -> list[str]:
    text = "\n".join(l for l in SCHEMA_FILE.read_text(encoding="utf-8").splitlines() if not l.strip().startswith("//"))
    return [s.strip() for s in text.split(";") if s.strip()]


def apply_schema(session) -> None:
    for stmt in schema_statements():
        session.run(stmt).consume()


def reset_db(session) -> None:
    session.run("MATCH (n) CALL (n) { DETACH DELETE n } IN TRANSACTIONS OF 5000 ROWS").consume()


def count_stats(session) -> dict[str, dict[str, int]]:
    noder = {}
    for label in NODE_KEYS:
        noder[label] = session.run(f"MATCH (n:{label}) RETURN count(n) AS c").single()["c"]
    rels = {}
    for typ in sorted({t for t, _, _ in REL_PROPS}):
        rels[typ] = session.run(f"MATCH ()-[r:{typ}]->() RETURN count(r) AS c").single()["c"]
    return {"noder": noder, "relationer": rels}


def load(
    extractions: Iterable[Extraction],
    uri: str = config.NEO4J_URI,
    user: str = config.NEO4J_USER,
    password: str = config.NEO4J_PASSWORD,
    database: str = config.NEO4J_DATABASE,
    reset: bool = False,
    batch_size: int = 500,
) -> dict:
    """Indlæs extractions i Neo4j. Returnerer stats: antal noder/relationer pr. type i databasen
    (`noder`, `relationer`) samt hvor mange rækker der blev sendt (`indlaest_noder`, `indlaest_relationer`)."""
    from neo4j import GraphDatabase

    g = build_graph(extractions)
    # Stamnoder først, derefter Afgoerelse og øvrige.
    order = ["Lovomraade", "Udfald", "Emne", "Afgoerelse"] + [
        l for l in NODE_KEYS if l not in ("Lovomraade", "Udfald", "Emne", "Afgoerelse")
    ]
    with GraphDatabase.driver(uri, auth=(user, password)) as driver:
        with driver.session(database=database) as session:
            if reset:
                reset_db(session)
            apply_schema(session)
            for label in order:
                rows = list(g.nodes.get(label, {}).values())
                if rows:
                    _run_batches(session, _node_query(label), rows, batch_size)
            # Forældede regex-relationer: afgørelser der loades igen, får deres udtrukne relationer genskabt,
            # så fx et emne, som en ny udtræksversion ikke længere finder, ikke bliver hængende.
            _slet_regex_relationer(session, list(g.nodes.get("Afgoerelse", {})), batch_size)
            for (typ, al, bl), d in g.rels.items():
                rows = [{"a": a, "b": b, "p": p} for (a, b), p in d.items()]
                if rows:
                    _run_batches(session, _rel_query(typ, al, bl), rows, batch_size)
            # Opløs eventuelle tidligere ReferenceAfgoerelse-kanter når mål-afgørelsen nu findes i grafen
            session.run(
                "MATCH (src:Afgoerelse)-[old:CITERER_AFGOERELSE]->(ref:ReferenceAfgoerelse) "
                "WHERE ref.jnr IS NOT NULL "
                "MATCH (dst:Afgoerelse) WHERE dst <> src AND ref.jnr IN dst.jnr "
                "MERGE (src)-[nw:CITERER_AFGOERELSE]->(dst) "
                "ON CREATE SET nw = properties(old) "
                "DELETE old"
            ).consume()
            session.run(
                "MATCH (ref:ReferenceAfgoerelse) WHERE NOT (ref)--() DELETE ref"
            ).consume()
            stats = count_stats(session)
    stats["indlaest_noder"] = {l: len(v) for l, v in g.nodes.items()}
    stats["indlaest_relationer"] = {}
    for (typ, al, bl), d in g.rels.items():
        stats["indlaest_relationer"][typ] = stats["indlaest_relationer"].get(typ, 0) + len(d)
    return stats


def iter_extracted(path: Path | str = config.EXTRACTED_DIR) -> Iterator[Extraction]:
    for f in sorted(Path(path).glob("*.json")):
        yield Extraction.from_dict(json.loads(f.read_text(encoding="utf-8")))


def load_dir(path: Path | str = config.EXTRACTED_DIR, **kw) -> dict:
    """Læs data/extracted/*.json og indlæs dem."""
    return load(iter_extracted(path), **kw)


if __name__ == "__main__":  # python -m mfkn_graph.graph.load_neo4j [--reset]
    import sys

    print(json.dumps(load_dir(reset="--reset" in sys.argv), ensure_ascii=False, indent=2))
