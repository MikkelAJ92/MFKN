"""Efterbehandling af praksislinjer: aktualitet og overlap (uden Neo4j)."""
from mfkn_graph.praksis import efterbehandling as E


def test_gruppe_fra_navn():
    assert E.gruppe_fra_navn("familie:miljoevurdering – Miljøvurdering (VVM og planer/programmer) (klynge 3/42)") == \
        ("familie", "miljoevurdering")
    assert E.gruppe_fra_navn("bestemmelse:planloven § 35 (klynge 1/2)") == ("bestemmelse", "planloven § 35")
    assert E.gruppe_fra_navn("emne:støj") == ("emne", "støj")
    assert E.gruppe_fra_navn(None) == (None, None)


def test_aktualitet():
    ud = E.aktualitet([{"id": "p1", "gruppe_navn": "bestemmelse:planloven § 35", "senest_bekraeftet": "2016-05-01"},
                       {"id": "p2", "gruppe_navn": "emne:støj", "senest_bekraeftet": "2024-05-01"}], idag="2026-12-07")
    assert [x[:10] for x in ud[0]["lovskift_efter"]] == ["2017-02-01", "2017-06-15"]
    assert len(ud[0]["aktualitet_advarsler"]) == 3
    assert ud[1] == {"id": "p2", "lovskift_efter": [], "aktualitet_advarsler": []}


def _l(id, v, afg=(), rs=(), styrke="begyndende", n=1):
    return {"id": id, "embedding": v, "afg": list(afg), "rs": list(rs), "styrke": styrke, "antal_afgoerelser": n}


def test_overlap_og_dubletter_uden_kaedning():
    import math
    c = lambda grader: [math.cos(math.radians(grader)), math.sin(math.radians(grader))]
    # a–b og b–c: 10° (cos .985) er dubletter; a–c: 20° (cos .9397) er overlap, men ikke dublet
    linjer = [_l("a", c(0), afg=["x"], styrke="fast_praksis", n=5), _l("b", c(10), afg=["y"]),
              _l("c", c(20), afg=["z"], n=2), _l("d", c(80))]
    par, dub = E.overlap(linjer)
    assert {(p["a"], p["b"]) for p in par} == {("a", "b"), ("b", "c"), ("a", "c")}
    # a er stærkest og samler kun sine direkte dublet-naboer (b); c kædes ikke på via b
    assert dub == {"b": "a"}
    assert "d" not in dub and all("d" not in (p["a"], p["b"]) for p in par)


def test_overlap_kraever_grundlag_ved_moderat_lighed():
    import math
    v1, v2 = [1.0, 0.0], [math.cos(math.radians(22)), math.sin(math.radians(22))]  # cos ≈ .927
    assert E.overlap([_l("a", v1), _l("b", v2)]) == ([], {})
    par, dub = E.overlap([_l("a", v1, rs=["r1"]), _l("b", v2, rs=["r1"])])
    assert len(par) == 1 and par[0]["faelles_rs"] == 1 and not par[0]["dublet"] and dub == {}


def test_dublet_ved_samme_afgoerelser_eller_samme_titel():
    import math
    v = lambda grader: [math.cos(math.radians(grader)), math.sin(math.radians(grader))]
    # cos(27°) ≈ .891: under de almindelige dublet-tærskler
    a, b = v(0), v(27)
    assert E.overlap([_l("a", a, afg=["x", "y"]), _l("b", b, afg=["z"])]) == ([], {})
    # næsten de samme afgørelser (2 af 2) -> dublet
    par, dub = E.overlap([_l("a", a, afg=["x", "y"], styrke="fast_praksis"), _l("b", b, afg=["x", "y", "z"])])
    assert len(par) == 1 and par[0]["dublet"] and dub == {"b": "a"}
    # kun én fælles afgørelse er ikke nok
    assert E.overlap([_l("a", a, afg=["x"]), _l("b", b, afg=["x"])])[1] == {}
    # samme titel (store/små bogstaver og tegnsætning ligegyldige) -> dublet, også uden fælles afgørelser
    la, lb = _l("a", a, styrke="fast_praksis"), _l("b", b)
    la["titel"], lb["titel"] = "Kumulation med andre projekter ved screening", "kumulation med andre projekter ved screening."
    assert E.overlap([la, lb])[1] == {"b": "a"}
    # forskellig titel og for lav lighed -> intet
    lb["titel"] = "Noget andet"
    assert E.overlap([la, lb]) == ([], {})
