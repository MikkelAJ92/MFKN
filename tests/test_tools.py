"""Tests af MCP-værktøjernes Python-lag (tools/db, format, queries).

Enhedstests kører uden Neo4j. Integrationstests rammer den FULDE, loadede graf (read-only) og kører kun med
`MFKN_TEST_GRAPH=1` — de sletter/ændrer intet.
"""
from __future__ import annotations

import json
import os
import sys
import types

import pytest

from mfkn_graph.tools import db, queries as q
from mfkn_graph.tools.format import AFG_KORT_RETURN, afg_kort, afkort, snippet

GRAF = pytest.mark.skipif(os.environ.get("MFKN_TEST_GRAPH") != "1",
                          reason="Sæt MFKN_TEST_GRAPH=1 for tests mod den fulde Neo4j-graf (read-only)")


# ---------------------------------------------------------------------------
# format
# ---------------------------------------------------------------------------

class TestFormat:
    def test_afg_kort_felter_og_dato(self):
        import datetime as dt
        rec = {"id": "x", "jnr": ["23/04985", "23/04986"], "dato": dt.date(2025, 11, 14), "titel": "T",
               "udfald": ["Ophævelse", "Ophævelse", None], "paaklaget_myndighed": ["Miljøstyrelsen"],
               "lovomraader": ["Havmiljøloven"], "url": "https://x/1"}
        k = afg_kort(rec, score=1.5, uddrag=None)
        assert set(k) == {"id", "jnr", "dato", "titel", "udfald", "paaklaget_myndighed", "lovomraader", "url", "score"}
        assert k["dato"] == "2025-11-14"
        assert k["jnr"] == "23/04985, 23/04986"
        assert k["udfald"] == ["Ophævelse"]  # dubletter og None fjernet
        json.dumps(k)

    def test_afg_kort_mangler(self):
        k = afg_kort({"id": "x"})
        assert k["dato"] is None and k["udfald"] == [] and k["titel"] is None

    def test_afkort(self):
        s = "ord " * 200
        a = afkort(s, 50)
        assert len(a) <= 51 and a.endswith("…")
        assert afkort("kort", 50) == "kort"
        assert afkort(None) is None

    def test_titel_afkortes(self):
        k = afg_kort({"id": "x", "titel": "meget " * 100})
        assert len(k["titel"]) < 200

    def test_snippet_finder_bojet_term(self):
        tekst = "A " * 300 + "Nævnet vurderer klapningen af oprensningsmateriale. " + "B " * 300
        sn = snippet(tekst, ["klapning"])
        assert "klapning" in sn
        assert len(sn) < 400

    def test_projektion_har_alle_felter(self):
        for felt in ("AS id", "AS jnr", "AS dato", "AS titel", "AS url", "AS udfald", "AS paaklaget_myndighed",
                     "AS lovomraader"):
            assert felt in AFG_KORT_RETURN


# ---------------------------------------------------------------------------
# db
# ---------------------------------------------------------------------------

class TestDb:
    def test_clean_datoer(self):
        import neo4j.time as nt
        r = db._clean({"d": nt.Date(2025, 1, 2), "l": [nt.DateTime(2025, 1, 2, 3, 4, 5)], "x": 1})
        assert r["d"] == "2025-01-02"
        assert r["l"][0].startswith("2025-01-02T03:04:05")
        json.dumps(r)

    def test_klar_fejl_hvis_neo4j_nede(self, monkeypatch):
        from neo4j.exceptions import ServiceUnavailable

        class Fake:
            def execute_query(self, *a, **k):
                raise ServiceUnavailable("nede")

        monkeypatch.setattr(db, "get_driver", lambda: Fake())
        monkeypatch.setenv("NEO4J_URI", "bolt://localhost:1")
        with pytest.raises(db.DatabaseError, match="Kan ikke forbinde til Neo4j på bolt://localhost:1.*startet"):
            db.read("RETURN 1")

    def test_read_bruger_read_routing(self, monkeypatch):
        from neo4j import RoutingControl
        seen = {}

        class Fake:
            def execute_query(self, query, **kw):
                seen.update(kw)
                return [], None, []

        monkeypatch.setattr(db, "get_driver", lambda: Fake())
        assert db.read("RETURN $x", x=1) == []
        assert seen["routing_"] == RoutingControl.READ
        assert seen["parameters_"] == {"x": 1}

    def test_vaerktoejsfunktioner_returnerer_fejl_dict(self, monkeypatch):
        def boom(*a, **k):
            raise db.DatabaseError("Kan ikke forbinde til Neo4j på x — er databasen startet?")

        monkeypatch.setattr(db, "read", boom)
        q.clear_cache()
        r = q.vokabular("udfald")
        assert "Kan ikke forbinde" in r["fejl"]


# ---------------------------------------------------------------------------
# input-normalisering
# ---------------------------------------------------------------------------

class TestDatoer:
    @pytest.mark.parametrize("inp,slut,forv", [
        ("2020", False, "2020-01-01"), ("2020", True, "2020-12-31"), ("2020-02", True, "2020-02-29"),
        ("2021-02", True, "2021-02-28"), ("2020-03-15", False, "2020-03-15"), ("15-03-2020", False, "2020-03-15"),
        (None, False, None), ("", False, None),
    ])
    def test_gyldige(self, inp, slut, forv):
        assert q.parse_dato(inp, slut) == forv

    @pytest.mark.parametrize("inp", ["2020-13", "i går", "2020-02-30", "20"])
    def test_ugyldige(self, inp):
        with pytest.raises(q._Hjaelp):
            q.parse_dato(inp)


class TestLimitOgNorm:
    def test_limit(self):
        assert q._limit(None) == 10
        assert q._limit(0) == 1
        assert q._limit(500) == 50
        assert q._limit("7") == 7
        assert q._limit("abc") == 10

    def test_norm_aa_og_case(self):
        assert q._norm("  Aarhus   Kommune ") == q._norm("århus kommune")

    def test_liste(self):
        assert q._liste("a, b; c") == ["a", "b", "c"]
        assert q._liste(["x", " y "]) == ["x", "y"]
        assert q._liste(None) == []

    KAND = ["Ophævelse", "Ophævelse og hjemvisning", "Medhold", "Ikke medhold", "Stadfæstelse"]

    def test_match_eksakt_foerst(self):
        assert q._match_vaerdi("medhold", self.KAND, "udfald", "udfald") == ["Medhold"]
        assert q._match_vaerdi("MEDHOLD", self.KAND, "udfald", "udfald") == ["Medhold"]

    def test_match_delstreng_alle(self):
        r = q._match_vaerdi("ophævelse", self.KAND, "udfald", "udfald", eksakt_foerst=False)
        assert r == ["Ophævelse", "Ophævelse og hjemvisning"]

    def test_match_boejning_stamme(self):
        assert q._match_vaerdi("ophævet", self.KAND, "udfald", "udfald", eksakt_foerst=False) == \
            ["Ophævelse", "Ophævelse og hjemvisning"]
        assert q._match_vaerdi("stadfæstet", self.KAND, "udfald", "udfald") == ["Stadfæstelse"]

    def test_ukendt_giver_forslag(self):
        with pytest.raises(q._Hjaelp) as e:
            q._match_vaerdi("solcelleparker", ["solcelleanlæg", "støj"], "emne", "emner")
        assert "solcelleanlæg" in e.value.besked and "vokabular('emner')" in e.value.besked

    def test_flere_vaerdier(self):
        assert q._match_vaerdi("medhold, stadfæstelse", self.KAND, "udfald", "udfald") == ["Medhold", "Stadfæstelse"]

    def test_ukendt_dimension_og_vokabulartype(self):
        r = q.statistik("foo")
        assert r["resultater"] == [] and "udfald" in r["bemaerkning"]
        r = q.statistik("myndighdetype")
        assert "myndighedstype" in r["bemaerkning"]
        r = q.vokabular("xx")
        assert r["resultater"] == [] and "lovomraader" in r["bemaerkning"]


# ---------------------------------------------------------------------------
# Lucene
# ---------------------------------------------------------------------------

class TestLucene:
    def test_specialtegn_escapes(self):
        assert q.lucene_escape("a+b (c) d:e") == r"a\+b \(c\) d\:e"
        assert q.lucene_escape("VVM-screening") == r"VVM\-screening"
        assert q.lucene_escape("foo && bar") == "foo bar"  # ren symbol-støj fjernes
        assert q.lucene_escape("sti/til") == r"sti\/til"

    def test_citationstegn_bevares(self):
        assert q.lucene_escape('"opsættende virkning" klage') == '"opsættende virkning" klage'

    def test_operatorer_bevares(self):
        assert q.lucene_escape("klapning AND tilladelse") == "klapning AND tilladelse"
        assert q.lucene_escape("støj OR lugt") == "støj OR lugt"
        assert q.lucene_escape("støj NOT skydebane") == "støj NOT skydebane"

    def test_smaa_operatorer_er_almindelige_ord(self):
        assert q.lucene_escape("and or") == "and or"

    def test_hængende_operatorer_fjernes(self):
        assert q.lucene_escape("AND støj OR") == "støj"
        assert q.lucene_escape("støj AND OR lugt") == "støj OR lugt"

    def test_uafsluttet_citationstegn_escapes(self):
        assert q.lucene_escape('støj "uafsluttet') == r'støj \"uafsluttet'

    def test_wildcard_kun_som_praefiks(self):
        assert q.lucene_escape("solcelle*") == "solcelle*"
        assert q.lucene_escape("*støj") == r"\*støj"

    def test_backslash_i_frase(self):
        assert "\\" not in q.lucene_escape('"a\\b c"')

    def test_strategi_and_saa_or(self):
        assert q.lucene_queries("klapning tilladelse") == [("AND", "klapning AND tilladelse"),
                                                           ("OR", "klapning OR tilladelse")]
        assert q.lucene_queries("klapning") == [("enkelt", "klapning")]
        assert q.lucene_queries('"opsættende virkning" støj') == [("bruger", '"opsættende virkning" støj')]
        assert q.lucene_queries("   ") == []
        assert q.lucene_queries("&& ||") == []

    def test_injektion_kan_ikke_bryde_syntaks(self):
        for farlig in ["foo) OR (bar", "x:y", "a~2", "title:*", "[1 TO 5]", "{a}", "^3", "a\\", "!a", "\"\"", "-"]:
            for _tilstand, lq in q.lucene_queries(farlig):
                # ingen uescapede specialtegn uden for citationstegn
                uden_frase = "".join(part for i, part in enumerate(lq.split('"')) if i % 2 == 0)
                for ch in '()[]{}:^~!':
                    for i, c in enumerate(uden_frase):
                        if c == ch:
                            assert uden_frase[i - 1] == "\\", (farlig, lq)


# ---------------------------------------------------------------------------
# bestemmelse- og områdeparsing
# ---------------------------------------------------------------------------

class TestParseBestemmelse:
    @pytest.mark.parametrize("tekst,retsakt,paras", [
        ("mbl § 24 a", "miljøbeskyttelsesloven", ["24 a"]),
        ("MBL §24a", "miljøbeskyttelsesloven", ["24 a"]),
        ("miljøbeskyttelseslovens § 24a", "miljøbeskyttelsesloven", ["24 a"]),
        ("§ 33 i miljøbeskyttelsesloven", "miljøbeskyttelsesloven", ["33"]),
        ("§ 33 i mbl", "miljøbeskyttelsesloven", ["33"]),
        ("miljøvurderingsloven § 21", "miljøvurderingsloven", ["21"]),
        ("miljøvurderingslovens § 21, stk. 2, nr. 3", "miljøvurderingsloven", ["21"]),
        ("VVM § 21", "miljøvurderingsloven", ["21"]),
        ("habitatdirektivet artikel 6", "habitatdirektivet", ["art. 6"]),
        ("habitatdirektivets art. 6, stk. 3", "habitatdirektivet", ["art. 6"]),
        ("direktiv 92/43/EØF artikel 6", "habitatdirektivet", ["art. 6"]),
        ("havmiljøloven § 26", "havmiljøloven", ["26"]),
        ("§§ 19 og 20 i miljøbeskyttelsesloven", "miljøbeskyttelsesloven", ["19", "20"]),
        ("vvm-bekendtgørelsen § 2", "vvm-bekendtgørelsen", ["2"]),
        ("lov om miljøvurdering af planer og programmer og af konkrete projekter (VVM) § 8",
         "miljøvurderingsloven", ["8"]),
        ("miljøvurderingsloven bilag 6", "miljøvurderingsloven", ["bilag 6"]),
        ("habitatdirektivet bilag IV", "habitatdirektivet", ["bilag IV"]),
        ("miljøbeskyttelsesloven kap. 5", "miljøbeskyttelsesloven", ["kap. 5"]),
        ("mbl kapitel 5", "miljøbeskyttelsesloven", ["kap. 5"]),
        ("bekendtgørelse nr. 1640 af 13. december 2016 om godkendelse af listevirksomhed bilag 2",
         "miljøgodkendelsesbekendtgørelsen", ["bilag 2"]),
    ])
    def test_forstaar(self, tekst, retsakt, paras):
        p = q.parse_bestemmelse(tekst)
        assert p["retsakt_key"] == retsakt
        assert p["paragraffer"] == paras

    def test_mangler_lov(self):
        p = q.parse_bestemmelse("§ 33")
        assert p["retsakt_key"] is None and p["paragraffer"] == ["33"]

    def test_mangler_paragraf(self):
        p = q.parse_bestemmelse("habitatdirektivet")
        assert p["retsakt_key"] == "habitatdirektivet" and p["paragraffer"] == []

    def test_key_format_matcher_modellen(self):
        from mfkn_graph.models import bestemmelse_key
        from mfkn_graph.extract.laws import normalize_retsakt
        p = q.parse_bestemmelse("mbl § 24 a")
        assert bestemmelse_key(p["retsakt_key"], p["paragraffer"][0]) == "miljøbeskyttelsesloven § 24 a"
        p = q.parse_bestemmelse("habitatdirektivet artikel 6")
        assert bestemmelse_key(p["retsakt_key"], p["paragraffer"][0]) == "habitatdirektivet art. 6"
        p = q.parse_bestemmelse("miljøvurderingsloven bilag 6")
        assert bestemmelse_key(p["retsakt_key"], p["paragraffer"][0]) == "miljøvurderingsloven bilag 6"
        p = q.parse_bestemmelse("mbl kapitel 5")
        assert bestemmelse_key(p["retsakt_key"], p["paragraffer"][0]) == "miljøbeskyttelsesloven kap. 5"
        assert normalize_retsakt("mbl") == ("miljøbeskyttelsesloven", "Miljøbeskyttelsesloven", "lov")

    def test_fmt_hjemmel_liste_og_streng(self):
        assert q._fmt_hjemmel({"bestemmelse": "mbl § 33", "stk": ["1", "2"], "nr": ["3"]}) == "mbl § 33, stk. 1, 2, nr. 3"
        # Legacy streng må aldrig splittes tegn for tegn ("12" -> "12", ikke "1, 2")
        assert q._fmt_hjemmel({"bestemmelse": "mbl § 33", "stk": "12", "nr": "10"}) == "mbl § 33, stk. 12, nr. 10"


class TestParseOmraade:
    @pytest.mark.parametrize("tekst,forv", [
        ("Natura 2000 nr. 162", {"type": "natura2000", "nr": "162", "navn": None}),
        ("Natura 2000-område 116", {"type": "natura2000", "nr": "116", "navn": None}),
        ("H143", {"type": "habitatomraade", "nr": "H143", "navn": None}),
        ("h 143", {"type": "habitatomraade", "nr": "H143", "navn": None}),
        ("F95", {"type": "fuglebeskyttelsesomraade", "nr": "F95", "navn": None}),
        ("vandområde 206", {"type": "vandomraade", "nr": "206", "navn": None}),
        ("ramsar 27", {"type": "ramsar", "nr": "27", "navn": None}),
        ("Vadehavet", {"type": None, "nr": None, "navn": "vadehavet"}),
    ])
    def test_tolkning(self, tekst, forv):
        assert q.parse_omraade(tekst) == forv


# ---------------------------------------------------------------------------
# afsnitsopdeling (reserve når Tekstafsnit ikke findes)
# ---------------------------------------------------------------------------

TEKST = """Miljø- og Fødevareklagenævnet har truffet afgørelse efter havmiljølovens § 26. [1]

Miljø- og Fødevareklagenævnet ophæver afgørelsen.

1. Klagen til Miljø- og Fødevareklagenævnet

Afgørelsen er påklaget af en forening.

2. Sagens oplysninger

2.1 Naturforhold

Området er Natura 2000.

3. Miljø- og Fødevareklagenævnets bemærkninger og afgørelse

3.1 Miljø- og Fødevareklagenævnets prøvelse

Nævnet finder at tilladelsen er ugyldig.
"""


class TestAfsnit:
    def test_split_og_typer(self):
        s = q._split_tekst(TEKST)
        assert [x["sektionstype"] for x in s] == ["afgoerelse", "klagen", "sagens_oplysninger", "naevnets_vurdering"]
        assert "ugyldig" in s[-1]["tekst"]
        assert "Natura 2000" in s[2]["tekst"]  # underoverskrift 2.1 bliver i sektionen

    def test_vaelg_afsnit(self):
        s = q._split_tekst(TEKST)
        assert q._vaelg_afsnit(s, "naevnets_vurdering")[0]["sektionstype"] == "naevnets_vurdering"
        assert q._vaelg_afsnit(s, "Nævnets bemærkninger")[0]["sektionstype"] == "naevnets_vurdering"
        assert q._vaelg_afsnit(s, "klagen")[0]["overskrift"].startswith("1. Klagen")
        assert q._vaelg_afsnit(s, "oplysninger")[0]["sektionstype"] == "sagens_oplysninger"
        assert q._vaelg_afsnit(s, "findes ikke") == []

    def test_begraens(self):
        s = [{"overskrift": "a", "sektionstype": "andet", "tekst": "ord " * 1000}]
        ud, afkortet = q._begraens(s, 100)
        assert afkortet and len(ud[0]["tekst"]) < 150

    @pytest.mark.parametrize("o,t", [
        ("1. Klagen til Miljø- og Fødevareklagenævnet", "klagen"),
        ("3. Miljø- og Fødevareklagenævnets bemærkninger og afgørelse", "naevnets_vurdering"),
        ("Natur- og Miljøklagenævnets bemærkninger og afgørelse", "naevnets_vurdering"),
        ("2.4 Miljøstyrelsens bemærkninger til klagen", "bemaerkninger"),
        ("Retsgrundlag", "retsgrundlag"),
        ("2. Sagens oplysninger", "sagens_oplysninger"),
        (None, "afgoerelse"),
    ])
    def test_sektionstype(self, o, t):
        assert q._sektionstype(o) == t


# ---------------------------------------------------------------------------
# lignende_sager med mock af semantic()
# ---------------------------------------------------------------------------

class TestKontrolOgUdsnit:
    def test_qa_status(self):
        assert q._qa({}) == {}
        assert q._qa({"qa": "ikke json"}) == {}
        k = q._qa({"qa": json.dumps({"vurdering": "korrekt", "dato": "2026-12-08", "begrundelse": "ok"})})["kontrol"]
        assert k["status"] == "kontrolleret_korrekt" and k["begrundelse"] == "ok"
        assert "begrundelse" not in q._qa({"qa": json.dumps({"vurdering": "korrekt", "begrundelse": "ok"})},
                                          kort=True)["kontrol"]
        k = q._qa({"qa": json.dumps({"vurdering": "delvist_korrekt", "rettet": ["gaeldende_praksis"]})})["kontrol"]
        assert k["status"] == "kontrolleret_og_rettet" and k["rettede_felter"] == ["gaeldende_praksis"]
        k = q._qa({"qa": {"vurdering": "forkert"}})["kontrol"]
        assert k["status"] == "kontrolleret_fejl_ikke_rettet"

    def test_begraens_laeser_i_dele(self):
        ord_ = " ".join(f"ord{i}" for i in range(2000))
        sekt = [{"overskrift": "A", "sektionstype": "klagen", "tekst": ord_[:6000]},
                {"overskrift": "B", "sektionstype": "naevnets_vurdering", "tekst": ord_[6000:]}]
        total = sum(len(x["tekst"]) for x in sekt)
        laest, fra, runder = "", 0, 0
        while fra is not None and runder < 20:
            dele, info = q._begraens(sekt, 2500, fra)
            assert info["tegn_i_alt"] == total and info["fra_tegn"] == fra
            assert sum(len(d["tekst"].replace("[…]", "").strip()) for d in dele) <= 2600
            laest += " ".join(d["tekst"].replace("[…]", " ") for d in dele) + " "
            fra, runder = info["naeste_fra_tegn"], runder + 1
        assert fra is None and runder >= 4
        assert set(laest.split()) == set(ord_.split())  # intet tabt ved ordgrænserne


class TestLignendeMock:
    def _db(self, monkeypatch):
        def fake_read(query, **p):
            if "count(t)" in query:
                return [{"n": 5}]
            if "WHERE a.id IN $ids RETURN" in query and "AS udfald" in query:
                return [{"id": i, "jnr": ["24/00001"], "dato": "2024-01-01", "titel": "T " + i, "url": "u/" + i,
                         "udfald": ["Stadfæstelse"], "paaklaget_myndighed": ["X Kommune"], "lovomraader": ["L"]}
                        for i in p["ids"]]
            raise AssertionError("uventet query: " + query[:80])

        monkeypatch.setattr(q.db, "read", fake_read)

    def test_aggregerer_og_formaterer(self, monkeypatch):
        self._db(monkeypatch)
        called = {}

        def semantic(query, k=10, lovomraade=None, fra_dato=None, til_dato=None, sektionstyper=None, driver=None, **extra):
            called.clear()
            called.update(query=query, k=k, sektionstyper=sektionstyper, fra_dato=fra_dato, til_dato=til_dato, **extra)
            return [{"afgoerelse_id": "b", "score": 0.9,
                     "uddrag": [{"overskrift": "3. Nævnets vurdering", "sektionstype": "naevnets_vurdering",
                                 "tekst": "x " * 500, "score": 0.9}]},
                    {"afgoerelse_id": "a", "score": 0.8, "uddrag": []}]

        mod = types.ModuleType("mfkn_graph.search.semantic")
        mod.semantic = semantic
        monkeypatch.setitem(sys.modules, "mfkn_graph.search.semantic", mod)
        r = q.lignende_sager("biogas lugtgener", fra_dato="2020", limit=5)
        assert [x["id"] for x in r["resultater"]] == ["b", "a"]
        assert r["resultater"][0]["score"] == 0.9
        assert len(r["resultater"][0]["uddrag"][0]["tekst"]) < 450
        assert called["sektionstyper"] is None and called["fra_dato"] == "2020-01-01"
        r = q.lignende_sager("biogas", kun_naevnets_vurdering=True, til_dato="2024")
        assert called["sektionstyper"] == ["naevnets_vurdering"] and called["til_dato"] == "2024-12-31"

    def test_fallback_hvis_modul_mangler(self, monkeypatch):
        monkeypatch.setitem(sys.modules, "mfkn_graph.search.semantic", None)  # import -> ImportError
        monkeypatch.setattr(q, "soeg_afgoerelser", lambda **kw: {"resultater": [{"id": "z"}], "antal_i_alt": 1})
        r = q.lignende_sager("solcellepark nær Natura 2000 område")
        assert r["resultater"] == [{"id": "z"}]
        assert "ikke tilgængelig" in r["bemaerkning"]

    def test_tom_beskrivelse(self):
        r = q.lignende_sager("  ")
        assert r["resultater"] == [] and "Beskriv" in r["bemaerkning"]

    def test_ttl_cache_udloeber(self):
        n = 0

        @q._ttl_cache(ttl=0.02)
        def fn():
            nonlocal n
            n += 1
            return n

        assert fn() == 1 and fn() == 1
        fn.cache_clear()
        assert fn() == 2

    def test_praksis_embed_mismatch_varsles(self, monkeypatch):
        q.clear_cache()
        monkeypatch.setattr(q, "_praksis_meta_cache", lambda: {"embedding_model": "anden/model"})
        msg = q._praksis_embed_mismatch()
        assert msg and "anden/model" in msg


# ---------------------------------------------------------------------------
# Integrationstests mod den fulde graf (read-only)
# ---------------------------------------------------------------------------

@pytest.fixture(scope="module")
def graf():
    q.clear_cache()
    try:
        n = db.read("MATCH (a:Afgoerelse) RETURN count(a) AS n")[0]["n"]
    except db.DatabaseError as e:  # pragma: no cover
        pytest.skip(str(e))
    if n < 1000:
        pytest.skip(f"Grafen har kun {n} afgørelser — forventer den fulde graf")
    return n


def _ok_afg(a: dict) -> None:
    assert {"id", "jnr", "dato", "titel", "udfald", "paaklaget_myndighed", "lovomraader", "url"} <= set(a)
    assert a["url"].startswith("https://mfkn.naevneneshus.dk/afgoerelse/")
    assert a["dato"] is None or (isinstance(a["dato"], str) and len(a["dato"]) == 10)


@GRAF
class TestSoeg:
    def test_klapning_havmiljoe(self, graf):
        r = q.soeg_afgoerelser(tekst="klapning", lovomraade="havmiljø", limit=5)
        assert r["antal_i_alt"] >= 10 and len(r["resultater"]) == 5
        assert r["filtre"]["lovomraade"] == ["Havmiljøloven"]
        for a in r["resultater"]:
            _ok_afg(a)
            assert "Havmiljøloven" in a["lovomraader"]
            assert "klapning" in a["uddrag"].lower() or "klap" in a["uddrag"].lower()
        json.dumps(r)

    def test_uden_tekst_nyeste_foerst(self, graf):
        r = q.soeg_afgoerelser(limit=5)
        datoer = [a["dato"] for a in r["resultater"]]
        assert datoer == sorted(datoer, reverse=True)
        assert r["sorteret_efter"].startswith("dato")

    def test_filtre_kombineret(self, graf):
        r = q.soeg_afgoerelser(emne="støj", udfald="ophævelse", myndighed="Aarhus Kommune", fra_dato="2018", limit=50)
        for a in r["resultater"]:
            assert any("Ophævelse" in u for u in a["udfald"])
            assert a["dato"] >= "2018-01-01"
            assert "Aarhus Kommune" in a["paaklaget_myndighed"]

    def test_medhold_for_klager_alias(self, graf):
        r = q.soeg_afgoerelser(udfald="medhold for klager", limit=3)
        assert r["antal_i_alt"] > 500 and "Ophævelse og hjemvisning" in r["filtre"]["udfald"]

    def test_phrase_og_lucene_specialtegn(self, graf):
        r = q.soeg_afgoerelser(tekst='"opsættende virkning"', limit=3)
        assert r["antal_i_alt"] > 0
        for farlig in ["VVM-screening (solcelle)", "støj: skydebane [x]", "a && b || c", "§ 24 a", "klapning AND"]:
            r = q.soeg_afgoerelser(tekst=farlig, limit=2)
            assert "fejl" not in r, farlig

    def test_ukendt_emne_giver_forslag(self, graf):
        r = q.soeg_afgoerelser(emne="solcelleparker")
        assert r["resultater"] == [] and "solcelleanlæg" in r["bemaerkning"]
        r = q.soeg_afgoerelser(lovomraade="vindmoeller")
        assert r["resultater"] == [] and "vokabular" in r["bemaerkning"]

    def test_ingen_hits_forklarer(self, graf):
        r = q.soeg_afgoerelser(tekst="klapning", lovomraade="planer", udfald="afvisning")
        assert r["resultater"] == [] and "matcher teksten alene" in r["bemaerkning"]

    def test_ugyldig_dato(self, graf):
        r = q.soeg_afgoerelser(fra_dato="forleden")
        assert r["resultater"] == [] and "ÅÅÅÅ" in r["bemaerkning"]

    def test_limit_max_50(self, graf):
        r = q.soeg_afgoerelser(limit=500)
        assert r["viser"] == 50

    def test_or_fallback(self, graf):
        r = q.soeg_afgoerelser(tekst="klapning zzzzzzzzxx", limit=3)
        assert r["antal_i_alt"] > 0 and "mindst ét" in r["bemaerkning"]


@GRAF
class TestBestemmelse:
    def test_mbl_24a(self, graf):
        r = q.praksis_for_bestemmelse("mbl § 24 a")
        assert r["bestemmelse"] == "miljøbeskyttelsesloven § 24 a"
        assert r["antal_afgoerelser"] > 50 and r["antal_pr_aar"] and r["udfald"]
        assert len(r["nyeste"]) == 10
        _ok_afg(r["nyeste"][0])
        assert r["antal_som_hjemmel"] <= r["antal_afgoerelser"]

    @pytest.mark.parametrize("tekst,forv", [
        ("miljøbeskyttelseslovens § 24a", "miljøbeskyttelsesloven § 24 a"),
        ("§ 33 i miljøbeskyttelsesloven", "miljøbeskyttelsesloven § 33"),
        ("miljøvurderingsloven § 21", "miljøvurderingsloven § 21"),
        ("habitatdirektivet artikel 6", "habitatdirektivet art. 6"),
        ("VVM § 21", "miljøvurderingsloven § 21"),
    ])
    def test_formuleringer(self, graf, tekst, forv):
        r = q.praksis_for_bestemmelse(tekst, limit=3)
        assert r["bestemmelse"] == forv and r["antal_afgoerelser"] > 0

    def test_som_hjemmel_og_filtre(self, graf):
        a = q.praksis_for_bestemmelse("mbl § 42", limit=3)
        b = q.praksis_for_bestemmelse("mbl § 42", som_hjemmel=True, limit=3)
        assert b["antal_afgoerelser"] <= a["antal_afgoerelser"]
        c = q.praksis_for_bestemmelse("mbl § 42", fra_dato="2020", emne="støj", limit=3)
        assert min(int(y) for y in c["antal_pr_aar"]) >= 2020

    def test_bilag_taeller_via_retsspoergsmaal(self, graf):
        # bilag har ingen direkte henvisninger fra afgørelserne, men retsspørgsmål, der angår dem
        r = q.praksis_for_bestemmelse("miljøvurderingsloven bilag 6", limit=3)
        assert r["antal_afgoerelser"] > 50 and r["antal_som_hjemmel"] == 0 and r["nyeste"]

    def test_ukendt_bestemmelse_foreslaar(self, graf):
        r = q.praksis_for_bestemmelse("mbl § 24 b")
        assert r["resultater"] == [] and "24 a" in r["bemaerkning"]
        r = q.praksis_for_bestemmelse("§ 33")
        assert "miljøbeskyttelsesloven § 33" in r["bemaerkning"]
        r = q.praksis_for_bestemmelse("habitatdirektivet")
        assert "paragraf" in r["bemaerkning"].lower() or "artikel" in r["bemaerkning"].lower()


@GRAF
class TestHent:
    def test_jnr(self, graf):
        r = q.hent_afgoerelse(jnr="23/04985")
        _ok_afg(r)
        assert r["jnr"] == "23/04985" and r["lovomraader"] == ["Havmiljøloven"]
        assert r["hjemmel"] and any("havmiljøloven § 26" in h for h in r["hjemmel"])
        assert r["domme"] and r["omraader"] and r["emner"] and r["paaklagede"]
        assert {s["sektionstype"] for s in r["sektioner"]} >= {"naevnets_vurdering", "klagen"}
        assert "afsnit" not in r  # tekst kun på forlangende
        # kompakt standardvisning: metadata + kort analyse + praksislinjer, uden tekst
        assert len(json.dumps(r, ensure_ascii=False)) < 12500

    def test_id_og_jnr_giver_samme(self, graf):
        a = q.hent_afgoerelse(jnr="j.nr. 23/04985")
        b = q.hent_afgoerelse(id=a["id"])
        c = q.hent_afgoerelse(id=a["url"])
        assert a["id"] == b["id"] == c["id"]

    def test_afsnit_naevnets_vurdering(self, graf):
        r = q.hent_afgoerelse(jnr="23/04985", afsnit="naevnets_vurdering", max_tegn=3000)
        assert r["afsnit"] and r["afsnit"][0]["sektionstype"] == "naevnets_vurdering"
        assert sum(len(x["tekst"]) for x in r["afsnit"]) <= 3100
        assert "afkortet" in r["bemaerkning"]

    def test_afsnit_overskrift_delstreng(self, graf):
        r = q.hent_afgoerelse(jnr="23/04985", afsnit="Sagens oplysninger", max_tegn=2000)
        assert r["afsnit"][0]["sektionstype"] == "sagens_oplysninger"

    def test_med_tekst(self, graf):
        r = q.hent_afgoerelse(jnr="23/04985", med_tekst=True, max_tegn=1500)
        assert r["afsnit"][0]["tekst"].startswith("Miljø- og Fødevareklagenævnet har truffet afgørelse")

    def test_ukendt_afsnit_lister_tilgaengelige(self, graf):
        r = q.hent_afgoerelse(jnr="23/04985", afsnit="blablabla")
        assert "Tilgængelige afsnit" in r["bemaerkning"]

    def test_ukendt_jnr(self, graf):
        r = q.hent_afgoerelse(jnr="99/99999")
        assert r["resultater"] == [] and "23/04985" in r["bemaerkning"]
        assert "Angiv" in q.hent_afgoerelse()["bemaerkning"]

    def test_fra_tegn_laeser_videre(self, graf):
        a = q.hent_afgoerelse(jnr="23/04985", med_tekst=True, max_tegn=2000, analyse="ingen")
        assert "analyse" not in a
        del_ = a["tekstdel"]
        assert del_["fra_tegn"] == 0 and del_["naeste_fra_tegn"] and del_["tegn_i_alt"] > 2000
        b = q.hent_afgoerelse(jnr="23/04985", med_tekst=True, max_tegn=2000, fra_tegn=del_["naeste_fra_tegn"])
        assert b["tekstdel"]["fra_tegn"] == del_["naeste_fra_tegn"]
        assert b["afsnit"][0]["tekst"] != a["afsnit"][0]["tekst"]
        assert "fra_tegn" in a["bemaerkning"]

    def test_analyse_og_praksislinjer(self, graf):
        kort = q.hent_afgoerelse(jnr="23/04985")
        fuld = q.hent_afgoerelse(jnr="23/04985", analyse="fuld")
        assert kort["analyse"]["resume"] and kort["analyse"]["retsspoergsmaal"]
        assert len(json.dumps(fuld["analyse"], ensure_ascii=False)) > len(json.dumps(kort["analyse"], ensure_ascii=False))
        pl = kort["praksislinjer"]
        assert pl and len(pl) <= 6
        for p in pl:
            assert p["id"].startswith("pl-") and p["rolle"] and p["retsspoergsmaal"]
            assert set(p["rolle"]) <= {"ledende", "stoettende", "afvigende"}

    def test_aeldre_afgoerelse_uden_overskrifter(self, graf):
        id_ = db.read("MATCH (a:Afgoerelse) WHERE a.aar < 2000 RETURN a.id AS id LIMIT 1")[0]["id"]
        r = q.hent_afgoerelse(id=id_, afsnit="naevnets_vurdering")
        assert r.get("afsnit") or "Tilgængelige afsnit" in r["bemaerkning"]


@GRAF
class TestOmraade:
    def test_natura_162(self, graf):
        r = q.praksis_for_omraade("Natura 2000 nr. 162")
        assert r["omraader"][0]["nr"] == "162" and r["antal_i_alt"] >= 3
        _ok_afg(r["resultater"][0])
        assert "uddrag" in r["resultater"][0]

    def test_habitat_og_navn(self, graf):
        assert q.praksis_for_omraade("H143")["antal_i_alt"] > 0
        r = q.praksis_for_omraade("Vadehavet", limit=3)
        assert len(r["omraader"]) >= 2 and r["antal_i_alt"] > 20

    def test_vandomraade(self, graf):
        r = q.praksis_for_omraade("vandområde 206")
        assert r["omraader"][0]["type"] == "vandomraade"

    def test_ukendt(self, graf):
        r = q.praksis_for_omraade("Atlantis")
        assert r["resultater"] == [] and "Natura 2000 nr." in r["bemaerkning"]


@GRAF
class TestStatistik:
    def test_myndighedstype(self, graf):
        r = q.statistik("myndighedstype")
        v = {x["vaerdi"]: x for x in r["resultater"]}
        assert v["kommune"]["antal"] > 2000 and 0 < v["kommune"]["medhold_andel_pct"] < 100
        assert r["total"]["antal_afgoerelser"] > 3000

    def test_udfald_med_filtre(self, graf):
        r = q.statistik("udfald", myndighed="Miljøstyrelsen", emne="klapning")
        assert r["filtre"]["myndighed"] == ["Miljøstyrelsen"]
        navne = {x["vaerdi"] for x in r["resultater"]}
        assert "Ophævelse og hjemvisning" in navne

    @pytest.mark.parametrize("dim", ["udfald", "myndighedstype", "myndighed", "emne", "lovomraade", "aar"])
    def test_alle_dimensioner(self, graf, dim):
        r = q.statistik(dim, fra_dato="2022", limit=5)
        assert r["resultater"], dim
        assert all(x["antal"] > 0 for x in r["resultater"])

    def test_med_tekst(self, graf):
        r = q.statistik("aar", tekst="solcelle*")
        assert r["total"]["antal_afgoerelser"] > 10 and r["filtre"]["tekst"] == "solcelle*"

    def test_aar_sorteret(self, graf):
        v = [x["vaerdi"] for x in q.statistik("aar")["resultater"]]
        assert v == sorted(v)


@GRAF
class TestVokabular:
    @pytest.mark.parametrize("typ", ["lovomraader", "emner", "udfald", "myndighedstyper", "retsakter"])
    def test_typer(self, graf, typ):
        r = q.vokabular(typ)
        assert r["resultater"] and r["bemaerkning"]

    def test_indhold(self, graf):
        assert "Havmiljøloven" in {x["navn"] for x in q.vokabular("lovomraader")["resultater"]}
        assert "støj" in {x["navn"] for x in q.vokabular("emner")["resultater"]}
        u = {x["navn"]: x for x in q.vokabular("udfald")["resultater"]}
        assert u["Ophævelse"]["medhold_for_klager"] is True
        assert "miljøbeskyttelsesloven" in {x["key"] for x in q.vokabular("retsakter")["resultater"]}


@GRAF
class TestDomme:
    def test_weser(self, graf):
        r = q.citerede_domme("C-461/13", limit=5)
        assert r["domme"][0]["navn"] == "Weser" and r["antal_i_alt"] >= 10 and len(r["resultater"]) == 5
        assert "praemis" in r["resultater"][0]
        _ok_afg(r["resultater"][0])

    def test_variant_og_navn(self, graf):
        assert q.citerede_domme("c 461/13", limit=1)["domme"][0]["sagsnr"] == "C-461/13"
        assert q.citerede_domme("Weser", limit=1)["domme"][0]["sagsnr"] == "C-461/13"

    def test_mest_citerede(self, graf):
        r = q.citerede_domme(limit=5)
        n = [x["antal_afgoerelser"] for x in r["resultater"]]
        assert len(n) == 5 and n == sorted(n, reverse=True) and n[0] > 20

    def test_ukendt(self, graf):
        r = q.citerede_domme("C-999/99")
        assert r["resultater"] == [] and "Mest citerede" in r["bemaerkning"]


@GRAF
class TestRelaterede:
    def test_18_05071(self, graf):
        r = q.relaterede_afgoerelser(jnr="18/05071")
        assert r["udgangspunkt"]["jnr"] == "18/05071"
        assert r["citeres_af"]["antal"] > 0 and r["citeres_af"]["afgoerelser"]
        assert r["deler_hjemmel_emne_omraade"]
        for a in r["deler_hjemmel_emne_omraade"]:
            _ok_afg(a)
            assert a["id"] != r["udgangspunkt"]["id"] and a["faelles"]
        assert len(json.dumps(r, ensure_ascii=False)) < 15000

    def test_ligner_i_indhold(self, graf):
        r = q.relaterede_afgoerelser(jnr="23/04985", limit=5)
        lig = r["ligner_i_indhold"]
        assert 0 < len(lig) <= 5
        assert all(a["id"] != r["udgangspunkt"]["id"] and 0 < a["score"] <= 1 for a in lig)
        assert [a["score"] for a in lig] == sorted((a["score"] for a in lig), reverse=True)
        _ok_afg(lig[0])

    def test_ukendt(self, graf):
        assert q.relaterede_afgoerelser(jnr="99/99999")["resultater"] == []


@GRAF
class TestLignende:
    def _semantic_klar(self):
        try:
            from mfkn_graph.search import semantic  # noqa: F401
        except Exception:
            pytest.skip("mfkn_graph.search.semantic ikke tilgængelig")
        if not db.read("MATCH (t:Tekstafsnit) RETURN count(t) AS n")[0]["n"]:
            pytest.skip("Ingen Tekstafsnit i grafen (kør mfkn-graph embed)")

    def test_semantisk_eller_fallback(self, graf):
        r = q.lignende_sager("solcelleanlæg nær Natura 2000, nabo klager over screening", limit=5)
        assert r["resultater"]
        _ok_afg(r["resultater"][0])

    def test_semantisk_med_tekstafsnit(self, graf):
        self._semantic_klar()
        r = q.lignende_sager("biogasanlæg lugtgener nabo klager over miljøgodkendelse", limit=5)
        assert "ikke tilgængelig" not in (r.get("bemaerkning") or "")
        assert r["sorteret_efter"] == "semantisk lighed"
        assert r["resultater"][0]["uddrag"] and "score" in r["resultater"][0]


@GRAF
class TestDatagrundlagOgKontrol:
    def test_om_datagrundlag(self, graf):
        r = q.om_datagrundlag()
        assert r["afgoerelser"] == graf
        assert r["nyeste_afgoerelse"] >= "2025-01-01" and r["nyeste_afgoerelse"] in r["periode"]
        assert r["nyeste_afgoerelse"] in r["bemaerkning"]
        if r["praksislinjer"]:
            assert sum(r["praksislinjer_pr_styrke"].values()) == r["praksislinjer"]
            assert set(r["praksislinjer_kontrolleret"]) <= {"kontrolleret_korrekt", "kontrolleret_og_rettet",
                                                            "kontrolleret_fejl_ikke_rettet"}

    def test_kun_kontrollerede(self, graf):
        if not q.om_datagrundlag()["praksislinjer_kontrolleret"]:
            pytest.skip("Ingen kontrollerede praksislinjer i grafen")
        r = q.praksislinjer(kun_kontrollerede=True, limit=20)
        assert r["resultater"] and all("kontrol" in p for p in r["resultater"])
        assert "kontrol" in r["bemaerkning"]
        h = q.hent_praksislinje(r["resultater"][0]["id"])
        assert h["kontrol"]["status"] == r["resultater"][0]["kontrol"]["status"]
