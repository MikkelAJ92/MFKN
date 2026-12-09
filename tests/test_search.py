"""Tests af search/: chunking + sektionstype (rene) og semantic() mod den fulde, embeddede graf (MFKN_TEST_GRAPH=1, read-only)."""
from __future__ import annotations

import os

import pytest

from mfkn_graph.search.chunking import MAX, SEKTIONSTYPER, chunk_afgoerelse, sektionstype


def _html(*blocks: str) -> str:
    return "".join(blocks)


def h(n: int, t: str) -> str:
    return f"<h{n}>{t}</h{n}>"


def p(t: str) -> str:
    return f"<p>{t}</p>"


# --------------------------------------------------------------------------- sektionstype

@pytest.mark.parametrize("overskrift,forventet", [
    ("Afgørelse", "afgoerelse"),
    ("Miljø- og Fødevareklagenævnets afgørelse", "afgoerelse"),
    ("Klagen til Miljø- og Fødevareklagenævnet", "klagen"),
    ("1. Klagen til Natur- og Miljøklagenævnet", "klagen"),
    ("Klagepunkter", "klagen"),
    ("Klagers bemærkninger", "klagen"),
    ("Sagens oplysninger", "sagens_oplysninger"),
    ("2. Sagens oplysninger", "sagens_oplysninger"),
    ("Den påklagede afgørelse", "sagens_oplysninger"),
    ("Sagens baggrund", "sagens_oplysninger"),
    ("Aarhus Kommunes bemærkninger til klagen", "bemaerkninger"),
    ("Miljøstyrelsens bemærkninger til klagen", "bemaerkninger"),
    ("Parternes bemærkninger", "bemaerkninger"),
    ("Regelgrundlag", "retsgrundlag"),
    ("Retsgrundlag", "retsgrundlag"),
    ("Lovgrundlag", "retsgrundlag"),
    ("Miljø- og Fødevareklagenævnets bemærkninger og begrundelse", "naevnets_vurdering"),
    ("Miljø- og Fødevareklagenævnets bemærkninger og afgørelse", "naevnets_vurdering"),
    ("3. Miljø- og Fødevareklagenævnets vurdering", "naevnets_vurdering"),
    ("Nævnets vurdering", "naevnets_vurdering"),
    ("Natur- og Miljøklagenævnets bemærkninger og afgørelse", "naevnets_vurdering"),
    ("Klagenævnets begrundelse", "naevnets_vurdering"),
    ("Nævnets begrundelse", "naevnets_vurdering"),
    ("Støj", "andet"),
    ("", "andet"),
    (None, "andet"),
])
def test_sektionstype(overskrift, forventet):
    assert sektionstype(overskrift) == forventet
    assert forventet in SEKTIONSTYPER


# --------------------------------------------------------------------------- chunking (syntetisk)

def test_overskriftssti_og_arv():
    html = _html(
        p("Nævnet har truffet afgørelse."),
        h(2, "1. Klagen til Miljø- og Fødevareklagenævnet"), p("Klager har klaget over støj fra virksomheden."),
        h(2, "4. Miljø- og Fødevareklagenævnets bemærkninger og begrundelse"),
        h(3, "4.2 Støj"), p("Støjen overholder grænseværdierne i vilkårene, og nævnet stadfæster afgørelsen."),
        h(3, "4.3 Miljø- og Fødevareklagenævnets afgørelse"), p("Nævnet stadfæster."),
    )
    cs = chunk_afgoerelse("x", html)
    assert [c.id for c in cs] == [f"x#{i}" for i in range(len(cs))]
    assert cs[0].sektionstype == "afgoerelse" and cs[0].overskrift == ""
    stoej = next(c for c in cs if "Støjen overholder" in c.tekst)
    assert stoej.overskrift == ("4. Miljø- og Fødevareklagenævnets bemærkninger og begrundelse > 4.2 Støj")
    assert stoej.sektionstype == "naevnets_vurdering"  # arvet fra forælderen
    assert next(c for c in cs if "Nævnet stadfæster." in c.tekst).sektionstype == "naevnets_vurdering"
    assert next(c for c in cs if "Klager har klaget" in c.tekst).sektionstype == "klagen"
    assert all(c.afgoerelse_id == "x" for c in cs)


def test_titel_h1_er_indledning():
    cs = chunk_afgoerelse("t", _html(h(1, "Afgørelse i sag om støj i Herning"), p("Brødtekst."),
                                     h(2, "Sagens oplysninger"), p("Oplysninger " * 40)))
    assert cs[0].sektionstype == "afgoerelse" and "Brødtekst" in cs[0].tekst
    assert "Herning" not in cs[1].overskrift


def test_lange_sektioner_splittes_med_overlap():
    paras = [f"Afsnit {i}. " + ("støj fra anlægget og naboernes gener " * 12) for i in range(30)]
    cs = chunk_afgoerelse("l", _html(h(2, "Nævnets vurdering"), *[p(x) for x in paras]))
    assert len(cs) > 3
    assert all(len(c.tekst) <= MAX + 100 for c in cs)
    assert all(c.sektionstype == "naevnets_vurdering" for c in cs)
    # ét afsnits overlap mellem nabo-chunks
    for a, b in zip(cs, cs[1:]):
        assert a.tekst.split("\n\n")[-1] == b.tekst.split("\n\n")[0]
    # alle afsnit er med
    alle = "\n\n".join(c.tekst for c in cs)
    assert all(x.strip() in alle for x in paras)


def test_korte_afsnit_flettes_og_fodnoter_udelades():
    html = _html(
        h(2, "Sagens oplysninger"),
        p("Kort.<a href='#_ftn1' name='_ftnref1'>[1]</a>"), p("Også kort."),
        p("<a href='#_ftn1' name='_ftn1'>[1]</a> Fodnotetekst om bekendtgørelse 123"),
    )
    cs = chunk_afgoerelse("f", html)
    assert len(cs) == 1
    assert "Fodnotetekst" not in cs[0].tekst and "[1]" not in cs[0].tekst
    assert "Kort." in cs[0].tekst and "Også kort." in cs[0].tekst


def test_uden_overskrifter_chunkes_paa_laengde():
    paras = ["Gammel afgørelse afsnit %d. " % i + "tekst " * 150 for i in range(10)]
    cs = chunk_afgoerelse("g", _html(*[p(x) for x in paras]))
    assert len(cs) >= 3
    assert {c.sektionstype for c in cs} == {"andet"}
    assert all(c.overskrift == "" for c in cs)


def test_pseudo_overskrifter_i_aeldre_afgoerelser():
    html = _html(
        p("Nævnet har truffet afgørelse."),
        p("1. Klagen til Miljø- og Fødevareklagenævnet"), p("Klager har anført støj."),
        p("2. Sagens oplysninger"), p("Kommunen har meddelt tilladelse."),
        p("3. Miljø- og Fødevareklagenævnets bemærkninger og afgørelse"), p("Nævnet stadfæster afgørelsen."),
    )
    typer = {c.sektionstype for c in chunk_afgoerelse("p", html)}
    assert {"afgoerelse", "klagen", "sagens_oplysninger", "naevnets_vurdering"} <= typer


def test_afgoerelse_foer_klagen_forfremmes_ikke():
    # Ældre struktur med 'Afgørelse' (amtets afgørelse) efterfulgt af 'Klagen' (hvor nævnets begrundelse ligger sidst)
    html = _html(
        h(2, "Afgørelse"), p("Amtet gav etårig tilladelse til klapning. " * 20),
        h(2, "Klagen"), p("Foreningen klagede over tilladelsen. Nævnet stadfæster afgørelsen. " * 20),
    )
    cs = chunk_afgoerelse("old", html)
    assert not any(c.sektionstype == "naevnets_vurdering" for c in cs)


def test_tom_krop():
    assert chunk_afgoerelse("e", "") == []
    assert chunk_afgoerelse("e", None) == []


# --------------------------------------------------------------------------- chunking (rigtige afgørelser)

def test_fixtures_chunking(sample_rulings):
    nye = [r for r in sample_rulings if r["date"] >= "2014"]
    assert nye
    for r in sample_rulings:
        cs = chunk_afgoerelse(r["id"], r["body"])
        assert cs, r["title"]
        assert [c.nr for c in cs] == list(range(len(cs)))
        assert all(c.id == f"{r['id']}#{c.nr}" and c.sektionstype in SEKTIONSTYPER for c in cs)
        assert all(0 < len(c.tekst) <= MAX + 100 for c in cs)
        if r["date"] >= "2014":
            assert any(c.sektionstype == "naevnets_vurdering" for c in cs), r["title"]
        if r["date"] < "2010":
            assert {c.sektionstype for c in cs} == {"andet"}


# --------------------------------------------------------------------------- semantic() mod fuld graf (read-only)

graf = pytest.mark.skipif(os.environ.get("MFKN_TEST_GRAPH") != "1", reason="sæt MFKN_TEST_GRAPH=1 (fuld, embeddet graf)")


@pytest.fixture(scope="module")
def driver():
    from neo4j import GraphDatabase

    from mfkn_graph import config

    d = GraphDatabase.driver(config.NEO4J_URI, auth=(config.NEO4J_USER, config.NEO4J_PASSWORD))
    yield d
    d.close()


@graf
def test_semantic_format(driver):
    from mfkn_graph.search.semantic import semantic

    res = semantic("lugtgener fra biogasanlæg, nabo klager", k=5, driver=driver)
    assert 1 <= len(res) <= 5
    scores = [r["score"] for r in res]
    assert scores == sorted(scores, reverse=True)
    assert len({r["afgoerelse_id"] for r in res}) == len(res)  # aggregeret pr. afgørelse
    for r in res:
        assert set(r) == {"afgoerelse_id", "score", "uddrag"}
        assert 1 <= len(r["uddrag"]) <= 2
        for u in r["uddrag"]:
            assert set(u) == {"overskrift", "sektionstype", "tekst", "score"}
            assert len(u["tekst"]) <= 401


@graf
def test_semantic_relevans(driver):
    from mfkn_graph.search.semantic import semantic

    res = semantic("lugtgener fra biogasanlæg nabo klage", k=10, driver=driver)
    tekst = " ".join(u["tekst"].lower() for r in res for u in r["uddrag"])
    assert "biogas" in tekst or "lugt" in tekst


@graf
def test_semantic_filtre(driver):
    from mfkn_graph.search.semantic import semantic

    res = semantic("støj fra vindmøller", k=8, driver=driver, sektionstyper=["naevnets_vurdering"],
                   fra_dato="2020-01-01", til_dato="2022-12-31", lovomraade="miljøvurdering")
    assert res
    ids = [r["afgoerelse_id"] for r in res]
    with driver.session(default_access_mode="READ") as s:
        rows = s.run("MATCH (a:Afgoerelse) WHERE a.id IN $ids RETURN a.dato.year AS y, "
                     "[(a)-[:I_LOVOMRAADE]->(l) | l.navn] AS lov", ids=ids).data()
    assert len(rows) == len(ids)
    assert all(2020 <= r["y"] <= 2022 for r in rows)
    assert all(any("miljøvurdering" in n.lower() for n in r["lov"]) for r in rows)
    assert all(u["sektionstype"] == "naevnets_vurdering" for r in res for u in r["uddrag"])


@graf
def test_semantic_hybrid_og_tom(driver):
    from mfkn_graph.search.semantic import semantic

    assert semantic("   ", driver=driver) == []
    res = semantic("klapning af havnesediment med TBT", k=5, driver=driver, hybrid=True)
    assert res and all(0 < r["score"] <= 1.0001 for r in res)
    vec = semantic("klapning af havnesediment med TBT", k=5, driver=driver, hybrid=False)
    assert vec and all(0 < r["score"] <= 1.0001 for r in vec)


@graf
def test_graf_daekning(driver):
    with driver.session(default_access_mode="READ") as s:
        manglende = s.run("MATCH (a:Afgoerelse) WHERE NOT EXISTS { (:Tekstafsnit)-[:I_AFGOERELSE]->(a) } "
                          "AND a.tekst IS NOT NULL AND size(a.tekst) > 200 RETURN count(a) AS n").single()["n"]
        idx = s.run("SHOW INDEXES YIELD name, state WHERE name IN ['tekstafsnit_embedding','tekstafsnit_tekst'] "
                    "RETURN name, state").data()
    assert manglende == 0
    assert {i["name"]: i["state"] for i in idx} == {"tekstafsnit_embedding": "ONLINE", "tekstafsnit_tekst": "ONLINE"}
