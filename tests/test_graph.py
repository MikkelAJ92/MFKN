"""Tests af graf-laget: CSV-eksport og jnr-opløsning (rene), samt load mod rigtig Neo4j (marker `neo4j`)."""
from __future__ import annotations

import csv
import json
import os
import re
from pathlib import Path

import pytest

from mfkn_graph import config
from mfkn_graph.graph import export_csv as ecsv
from mfkn_graph.graph import load_neo4j as ln
from mfkn_graph.models import (
    AfgoerelseInfo, AfgoerelseRef, BestemmelseRef, DomRef, EmneRef, Extraction, HjemmelRef,
    Lovomraade, MyndighedRef, OmraadeRef, PaaklagetRef, RetsaktRef, UdfaldRef, UdgaveRef,
)

QUERIES = Path(__file__).parent.parent / "queries"


def make_extractions() -> list[Extraction]:
    """To små syntetiske afgørelser. B citerer A (via jnr), en uløst reference og sig selv."""
    a = Extraction(
        afgoerelse=AfgoerelseInfo(
            id="id-a", titel="Klapning af havbundsmateriale i Slagelse", dato="2020-05-04",
            publiceret="2020-06-01T10:00:00+00:00", jnr=["19/00001", "19/00001"],
            url="https://mfkn.naevneneshus.dk/afgoerelse/id-a", udsteder="Miljø- og Fødevareklagenævnet",
            lovomraader=[Lovomraade(id="lo-hav", navn="Havmiljøloven")],
            resume="Resumé om klapning", tekst="Nævnet ophæver tilladelsen til klapning af havbundsmateriale.",
            er_naevnsafgoerelse=True, indbragt_for_domstol=False, er_principafgoerelse=True,
            klagegebyr_tilbagebetales=True, afgjort_af="naevnet",
        ),
        hjemmel=[
            HjemmelRef("havmiljøloven", "26", None, None, "havmiljølovens § 26"),
            HjemmelRef("havmiljøloven", "26", "1", None, "havmiljølovens § 26, stk. 1"),
        ],
        bestemmelser=[
            BestemmelseRef("havmiljøloven", "26", ["1"], 4, "§ 26, stk. 1 ..."),
            BestemmelseRef("habitatdirektivet", "art. 6", ["3"], 2, "artikel 6, stk. 3 ..."),
        ],
        retsakter=[
            RetsaktRef("havmiljøloven", "Havmiljøloven", "lov", 5),
            RetsaktRef("vandrammedirektivet", "Vandrammedirektivet", "direktiv", 1),
        ],
        udgaver=[
            UdgaveRef("BEK-516-2020", "BEK", "516", "2020-04-23", "om klapning", "klapbekendtgørelsen", 14),
            UdgaveRef("DIR-2011/92/EU", "DIR", None, None, None, None, None),
        ],
        paaklagede=[
            PaaklagetRef(MyndighedRef("slagelse kommune", "Slagelse Kommune", "kommune"), "2019-12-01", "tilladelse"),
        ],
        udfald=[UdfaldRef("Ophævelse", "ophæver"), UdfaldRef("Ophævelse", "ophæver og")],
        emner=[EmneRef("klapning/havbundsmateriale", "titel"), EmneRef("klapning/havbundsmateriale", "tekst")],
        domme=[DomRef("EU:C-461/13", "EU-Domstolen", "C-461/13", "2015-07-01", "Weser", None, "50 og 69", "...")],
        omraader=[OmraadeRef("natura2000:162", "natura2000", "162", "Skælskør Fjord", "...")],
        kommuner=["Slagelse"],
    )
    b = Extraction(
        afgoerelse=AfgoerelseInfo(
            id="id-b", titel="Spildevand i Næstved", dato="2022-01-10", publiceret="2022-02-01T08:30:00+00:00",
            jnr=["21/00002"], url="https://mfkn.naevneneshus.dk/afgoerelse/id-b", udsteder="MFKN",
            lovomraader=[Lovomraade(id="lo-mbl", navn="Miljøbeskyttelsesloven"),
                         Lovomraade(id="lo-hav", navn="Havmiljøloven")],
            resume="", tekst="Stadfæster. Jf. tidligere afgørelse 19/00001.",
            er_naevnsafgoerelse=False, indbragt_for_domstol=True, er_principafgoerelse=None,
            klagegebyr_tilbagebetales=False, afgjort_af="formanden",
        ),
        hjemmel=[HjemmelRef("miljøbeskyttelsesloven", "19", None, None, "mbl § 19")],
        bestemmelser=[
            BestemmelseRef("miljøbeskyttelsesloven", "19", [], 1, "§ 19"),
            BestemmelseRef("havmiljøloven", "26", [], 1, "§ 26"),
        ],
        retsakter=[],
        udgaver=[],
        paaklagede=[PaaklagetRef(MyndighedRef("miljøstyrelsen", "Miljøstyrelsen", "styrelse"), None, None)],
        udfald=[UdfaldRef("Stadfæstelse", "stadfæster")],
        emner=[EmneRef("spildevand/udledning", "titel")],
        domme=[DomRef("UFR:U.2015.123H", "Højesteret", None, None, None, "U.2015.123H", None, "...")],
        afgoerelsesreferencer=[
            AfgoerelseRef("jnr:19/00001", "19/00001", None, "MFKN", "afgørelse 19/00001", "Jf. ..."),
            AfgoerelseRef("jnr:10/99999", "10/99999", "2010-01-01", "NMKN", "afgørelse 10/99999", "Jf. ..."),
            AfgoerelseRef("jnr:21/00002", "21/00002", None, "MFKN", "sig selv", "..."),  # selv-citat
        ],
        omraader=[OmraadeRef("natura2000:162", "natura2000", "162", None, "...")],
        kommuner=["Næstved"],
    )
    return [a, b]


# ---------------------------------------------------------------------------
# (a) Rene enhedstests


def test_build_graph_resolves_jnr_and_dedupes():
    g = ln.build_graph(make_extractions())
    assert g.nodes["Afgoerelse"]["id-a"]["jnr"] == ["19/00001"]
    assert g.nodes["Afgoerelse"]["id-a"]["aar"] == 2020
    assert g.nodes["Afgoerelse"]["id-a"]["udsteder_kode"] == "MFKN"
    assert g.nodes["Afgoerelse"]["id-b"]["udsteder_kode"] == "MFKN"
    # citat til korpus-afgørelse, uløst reference, selv-citat droppet
    assert list(g.rels[("CITERER_AFGOERELSE", "Afgoerelse", "Afgoerelse")]) == [("id-b", "id-a")]
    assert list(g.rels[("CITERER_AFGOERELSE", "Afgoerelse", "ReferenceAfgoerelse")]) == [("id-b", "jnr:10/99999")]
    assert list(g.nodes["ReferenceAfgoerelse"]) == ["jnr:10/99999"]
    # hjemmel dedupet til ét par, med stk/nr som string[]
    hj = g.rels[("HAR_HJEMMEL", "Afgoerelse", "Bestemmelse")][("id-a", "havmiljøloven § 26")]
    assert hj["stk"] == ["1"] and hj["nr"] == [] and "havmiljølovens § 26" in hj["raw"] and hj["metode"] == "regex/v1"
    # EU-artikel-nøgle, berigede retsakt-stubs, forkortelse og HOVEDRETSAKT
    assert "habitatdirektivet art. 6" in g.nodes["Bestemmelse"]
    assert g.nodes["Retsakt"]["habitatdirektivet"]["navn"] == "Habitatdirektivet"
    assert g.nodes["Retsakt"]["habitatdirektivet"]["type"] == "direktiv"
    assert g.nodes["Retsakt"]["havmiljøloven"]["type"] == "lov"
    assert g.nodes["Retsakt"]["havmiljøloven"]["forkortelse"] == "HML"
    assert ("lo-hav", "havmiljøloven") in g.rels[("HOVEDRETSAKT", "Lovomraade", "Retsakt")]
    assert ("slagelse kommune", "Slagelse") in g.rels[("ER_KOMMUNE", "Myndighed", "Kommune")]
    assert g.nodes["Udfald"]["Ophævelse"]["medhold_for_klager"] is True
    assert g.nodes["Udfald"]["Ophævelse"]["kategori"] == "realitet"
    assert g.nodes["Udfald"]["Stadfæstelse"]["medhold_for_klager"] is False
    assert g.nodes["Emne"]["klapning/havbundsmateriale"]["kategori"] == "aktivitet"
    assert g.rels[("HAR_EMNE", "Afgoerelse", "Emne")][("id-a", "klapning/havbundsmateriale")]["kilde"] == "titel"
    assert ("BEK-516-2020", "klapbekendtgørelsen") in g.rels[("UDGAVE_AF", "RetsaktUdgave", "Retsakt")]


def test_build_graph_multi_paaklaget_omraade_hierarki_og_afloest():
    a, _b = make_extractions()
    a.paaklagede.append(
        PaaklagetRef(MyndighedRef("slagelse kommune", "Slagelse Kommune", "kommune"), "2020-01-15", "screening")
    )
    a.omraader.append(
        OmraadeRef("habitatomraade:H143", "habitatomraade", "H143", "Skælskør", "...", del_af=["natura2000:162"])
    )
    a.retsakter.extend([
        RetsaktRef("vvm-bekendtgørelsen", "VVM-bekendtgørelsen", "bekendtgoerelse", 1),
        RetsaktRef("miljøvurderingsloven", "Miljøvurderingsloven", "lov", 1),
    ])
    g = ln.build_graph([a])
    pk = g.rels[("PAAKLAGET_AFGOERELSE_FRA", "Afgoerelse", "Myndighed")][("id-a", "slagelse kommune")]
    assert pk["antal"] == 2 and pk["datoer"] == ["2019-12-01", "2020-01-15"]
    assert pk["emner"] == ["tilladelse", "screening"]
    assert ("habitatomraade:H143", "natura2000:162") in g.rels[("DEL_AF_OMRAADE", "Omraade", "Omraade")]
    assert g.rels[("AFLOEST_AF", "Retsakt", "Retsakt")][("vvm-bekendtgørelsen", "miljøvurderingsloven")]["aar"] == 2017


def test_schema_statements_parse():
    stmts = ln.schema_statements()
    assert len(stmts) >= 25
    assert any("FULLTEXT" in s and "danish" in s for s in stmts)
    assert any("Meta" in s and "IS UNIQUE" in s for s in stmts)
    assert any("KlagerType" in s and "IS UNIQUE" in s for s in stmts)
    assert all(s.startswith("CREATE") for s in stmts)


def test_export_csv(tmp_path):
    cmd = ecsv.export_csv(make_extractions(), tmp_path)
    assert cmd.startswith("neo4j-admin database import full")
    assert (tmp_path / "import_command.txt").read_text().strip() == cmd

    def rows(name):
        with (tmp_path / name).open(encoding="utf-8", newline="") as f:
            return list(csv.reader(f))

    afg = rows("nodes_Afgoerelse.csv")
    assert afg[0][0] == "id:ID(Afgoerelse)"
    assert {"dato:date", "publiceret:datetime", "aar:int", "jnr:string[]", ":LABEL",
            "er_naevnsafgoerelse:boolean", "udsteder_kode", "har_bilag:boolean"} <= set(afg[0])
    rec = dict(zip(afg[0], afg[1]))
    assert rec["id:ID(Afgoerelse)"] == "id-a" and rec["jnr:string[]"] == "19/00001"  # dedupet
    assert rec["dato:date"] == "2020-05-04" and rec[":LABEL"] == "Afgoerelse"
    assert rec["er_naevnsafgoerelse:boolean"] == "true"
    assert dict(zip(afg[0], afg[2]))["indbragt_for_domstol:boolean"] == "true"

    cit = rows("rels_CITERER_AFGOERELSE__Afgoerelse__Afgoerelse.csv")
    assert cit[0][:3] == [":START_ID(Afgoerelse)", ":END_ID(Afgoerelse)", ":TYPE"]
    assert cit[1][:3] == ["id-b", "id-a", "CITERER_AFGOERELSE"]
    assert rows("rels_CITERER_AFGOERELSE__Afgoerelse__ReferenceAfgoerelse.csv")[1][1] == "jnr:10/99999"
    kom = rows("nodes_Kommune.csv")
    assert kom[0] == ["navn:ID(Kommune)", ":LABEL"]
    # alle relationers endepunkter findes som noder
    ids: dict[str, set] = {}
    for p in tmp_path.glob("nodes_*.csv"):
        r = rows(p.name)
        label = re.search(r"ID\((\w+)\)", r[0][0]).group(1)
        ids[label] = {x[0] for x in r[1:]}
    for p in tmp_path.glob("rels_*.csv"):
        r = rows(p.name)
        sl = re.search(r"START_ID\((\w+)\)", r[0][0]).group(1)
        el = re.search(r"END_ID\((\w+)\)", r[0][1]).group(1)
        for x in r[1:]:
            assert x[0] in ids[sl] and x[1] in ids[el], (p.name, x)
    hjemmel = rows("rels_HAR_HJEMMEL__Afgoerelse__Bestemmelse.csv")
    assert "metode" in hjemmel[0] and hjemmel[1][hjemmel[0].index("metode")] == "regex/v1"


# ---------------------------------------------------------------------------
# (b) Integrationstests mod Neo4j


def _neo4j_available() -> bool:
    try:
        from neo4j import GraphDatabase

        with GraphDatabase.driver(config.NEO4J_URI, auth=(config.NEO4J_USER, config.NEO4J_PASSWORD)) as d:
            d.verify_connectivity()
        return True
    except Exception:
        return False


@pytest.fixture(scope="module")
def driver():
    # Integrationstestene SLETTER hele databasen. Kør dem kun mod en test-instans:
    #   MFKN_TEST_NEO4J=1 pytest -m neo4j
    if os.environ.get("MFKN_TEST_NEO4J") != "1":
        pytest.skip("sæt MFKN_TEST_NEO4J=1 for at køre integrationstests (de sletter databasen)")
    if not _neo4j_available():
        pytest.skip(f"Neo4j svarer ikke på {config.NEO4J_URI}")
    from neo4j import GraphDatabase

    d = GraphDatabase.driver(config.NEO4J_URI, auth=(config.NEO4J_USER, config.NEO4J_PASSWORD))
    yield d
    d.close()


@pytest.fixture(scope="module")
def loaded(driver):
    s1 = ln.load(make_extractions(), reset=True)
    s2 = ln.load(make_extractions())
    return s1, s2


def q(driver, cypher, **params):
    with driver.session(database=config.NEO4J_DATABASE) as s:
        return [r.data() for r in s.run(cypher, **params)]


@pytest.mark.neo4j
def test_idempotent_and_counts(loaded):
    s1, s2 = loaded
    assert s1["noder"] == s2["noder"]
    assert s1["relationer"] == s2["relationer"]
    n, r = s2["noder"], s2["relationer"]
    assert n["Afgoerelse"] == 2 and n["Lovomraade"] == 2 and n["Kommune"] == 2
    assert n["ReferenceAfgoerelse"] == 1 and n["Dom"] == 2 and n["Udfald"] == 2 and n["Omraade"] == 1
    assert n["Bestemmelse"] == 3 and n["Retsakt"] == 5  # havmiljøloven, miljøbesk., habitat, vandramme, klapbek.
    assert r["CITERER_AFGOERELSE"] == 2
    assert r["I_LOVOMRAADE"] == 3 and r["HAR_UDFALD"] == 2 and r["VEDROERER_OMRAADE"] == 2
    assert r["HOVEDRETSAKT"] == 2


@pytest.mark.neo4j
def test_citations_and_types(driver, loaded):
    rows = q(driver, "MATCH (:Afgoerelse {id:'id-b'})-[r:CITERER_AFGOERELSE]->(t) "
                     "RETURN labels(t)[0] AS l, coalesce(t.id, t.key) AS k, r.metode AS m ORDER BY l")
    assert rows == [{"l": "Afgoerelse", "k": "id-a", "m": "regex/v1"},
                    {"l": "ReferenceAfgoerelse", "k": "jnr:10/99999", "m": "regex/v1"}]
    a = q(driver, "MATCH (a:Afgoerelse {id:'id-a'}) RETURN a.aar AS aar, a.udsteder_kode AS uk, "
                  "valueType(a.dato) AS dt, valueType(a.publiceret) AS pt, a.jnr AS jnr, toString(a.dato) AS d")[0]
    assert a["aar"] == 2020 and a["uk"] == "MFKN" and a["d"] == "2020-05-04" and a["jnr"] == ["19/00001"]
    assert a["dt"].startswith("DATE") and a["pt"].startswith("ZONED DATETIME")
    u = q(driver, "MATCH (u:Udfald) RETURN u.navn AS n, u.medhold_for_klager AS m, u.kategori AS k ORDER BY n")
    assert u == [{"n": "Ophævelse", "m": True, "k": "realitet"}, {"n": "Stadfæstelse", "m": False, "k": "realitet"}]
    h = q(driver, "MATCH (:Afgoerelse {id:'id-a'})-[r:HAR_HJEMMEL]->(b) RETURN b.key AS k, r.stk AS stk")
    assert h == [{"k": "havmiljøloven § 26", "stk": ["1"]}]
    k = q(driver, "MATCH (:Myndighed {key:'slagelse kommune'})-[:ER_KOMMUNE]->(k) RETURN k.navn AS n")
    assert k == [{"n": "Slagelse"}]
    d = q(driver, "MATCH (:Bestemmelse {key:'habitatdirektivet art. 6'})-[:DEL_AF]->(r) RETURN r.key AS k, r.navn AS n")
    assert d == [{"k": "habitatdirektivet", "n": "Habitatdirektivet"}]


@pytest.mark.neo4j
def test_fulltext_queryable(driver, loaded):
    rows = q(driver, "CALL db.index.fulltext.queryNodes('afg_tekst', $s) YIELD node, score "
                     "RETURN node.id AS id", s="klapning")
    assert [r["id"] for r in rows] == ["id-a"]
    # dansk stemming: "spildevandet" skal finde "Spildevand"
    rows = q(driver, "CALL db.index.fulltext.queryNodes('afg_tekst', 'afgørelse') YIELD node RETURN node.id AS id")
    assert {"id-b"} <= {r["id"] for r in rows}


@pytest.mark.neo4j
def test_resolves_previous_reference_and_preserves_coalesce(driver):
    """Loades den citerede afgørelse senere alene, skal ReferenceAfgoerelse-kanten opgraderes til Afgoerelse,
    og eksisterende ikke-null egenskaber på delte noder (Dom/Omraade) må ikke overskrives med null."""
    a, b = make_extractions()
    ln.load([b], reset=True)
    assert q(driver, "MATCH (r:ReferenceAfgoerelse) RETURN count(r) AS c")[0]["c"] == 2
    # Inkrementel load af kun a: b's gamle ReferenceAfgoerelse til 19/00001 skal opgraderes til a
    ln.load([a])
    assert q(driver, "MATCH (r:ReferenceAfgoerelse) RETURN count(r) AS c")[0]["c"] == 1
    assert q(driver, "MATCH (:Afgoerelse {id:'id-b'})-[r:CITERER_AFGOERELSE]->(:Afgoerelse {id:'id-a'}) RETURN count(r) AS c")[0]["c"] == 1
    # Indlæs b igen (hvor natura2000:162 har navn=None): a's navn 'Skælskør Fjord' skal bevares
    ln.load([b])
    assert q(driver, "MATCH (o:Omraade {key:'natura2000:162'}) RETURN o.navn AS n")[0]["n"] == "Skælskør Fjord"
    # Genindlæs hele fixturesættet så efterfølgende tests (fx query-tests) ser den fulde graf
    ln.load(make_extractions(), reset=True)


def _strip(text: str) -> str:
    return re.sub(r"(?m)^\s*//.*$", "", text)


def _query_files():
    return sorted(QUERIES.glob("*.cypher"))


def test_query_files_present():
    assert 8 <= len(_query_files()) <= 12 + 2


@pytest.mark.neo4j
@pytest.mark.parametrize("path", _query_files(), ids=lambda p: p.name)
def test_query_files_valid(driver, loaded, path):
    """Hver forespørgsel skal være syntaktisk gyldig og kunne køre mod testgrafen (parametre: `// @param`)."""
    text = path.read_text(encoding="utf-8")
    params = {m.group(1): json.loads(m.group(2)) for m in re.finditer(r"^//\s*@param\s+(\w+)\s*=\s*(.+)$", text, re.M)}
    code = re.sub(r"(?m)^\s*//.*$", "", text)
    statements = [s for s in code.split(";") if s.strip()]
    assert statements
    for s in statements:
        q(driver, s, **params)


@pytest.mark.neo4j
def test_query_results_sane(driver, loaded):
    text = (QUERIES / "03_afgoerelser_der_citerer_eu_dom.cypher").read_text(encoding="utf-8")
    rows = q(driver, _strip(text).split(";")[0], sagsnr="C-461/13")
    assert [r["titel"] for r in rows] == ["Klapning af havbundsmateriale i Slagelse"]
    text = (QUERIES / "09_kommuner_med_flest_ophaevelser.cypher").read_text(encoding="utf-8")
    rows = q(driver, _strip(text).split(";")[0])
    assert rows[0]["kommune"] == "Slagelse" and rows[0]["ophaevelser"] == 1


@pytest.mark.neo4j
def test_reload_fjerner_foraeldede_regex_relationer(driver, loaded):
    """Et emne, som udtrækket ikke længere finder, forsvinder ved genindlæsning; praksislagets KLAGET_AF bevares."""
    q(driver, "MATCH (a:Afgoerelse {id: 'id-a'}) MERGE (k:KlagerType {navn: 'nabo'}) "
              "MERGE (a)-[:KLAGET_AF {metode: 'llm/test'}]->(k)")
    exts = make_extractions()
    foer = {r["e"] for r in q(driver, "MATCH (:Afgoerelse {id: 'id-a'})-[:HAR_EMNE]->(e) RETURN e.navn AS e")}
    assert foer
    exts[0].emner = [EmneRef(navn="støj", kilde="titel")]
    try:
        ln.load(exts)
        efter = {r["e"] for r in q(driver, "MATCH (:Afgoerelse {id: 'id-a'})-[:HAR_EMNE]->(e) RETURN e.navn AS e")}
        assert efter == {"støj"}
        assert q(driver, "MATCH (:Afgoerelse {id: 'id-a'})-[r:KLAGET_AF]->() RETURN count(r) AS n")[0]["n"] == 1
        # citationer (inkl. opløste jnr-referencer) er genskabt
        assert q(driver, "MATCH ()-[r:CITERER_AFGOERELSE]->() RETURN count(r) AS n")[0]["n"] == 2
    finally:
        q(driver, "MATCH (k:KlagerType {navn: 'nabo'}) DETACH DELETE k")
        ln.load(make_extractions())
