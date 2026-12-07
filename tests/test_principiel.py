"""Principielle afgørelser ud fra henvisninger – rene funktioner (ingen database)."""
from mfkn_graph.praksis import principiel as p


def _m(id_, dato, jnr=None, titel="", udsteder="Natur- og Miljøklagenævnet", **kw):
    return {"id": id_, "dato": dato, "jnr": jnr or [id_], "titel": titel, "udsteder": udsteder, **kw}


class TestKlassificering:
    def test_kategorier(self):
        assert p.klassificer("Det følger af nævnets praksis, jf. afgørelse af 1. maj 2015.", "andet", False) == "praksis"
        assert p.klassificer("Nævnet bemærker, at afgørelsen af 1. maj 2015 ...", "naevnets_vurdering", False) == "praksis"
        assert p.klassificer("Klager har henvist til nævnets afgørelse af 1. maj 2015.", "naevnets_vurdering", False) == "part"
        assert p.klassificer("Afgørelsen af 1. maj 2015 nævnes.", "klagen", False) == "part"
        assert p.klassificer("Klager har anmodet om genoptagelse af nævnets afgørelse af 1. maj 2015.", "klagen", False) == "sagshistorik"
        assert p.klassificer("Ved afgørelse af 1. maj 2015 ophævede nævnet kommunens afgørelse.", "sagens_oplysninger", False) == "sagshistorik"
        assert p.klassificer("Hvad som helst", "naevnets_vurdering", True) == "sagshistorik"
        assert p.klassificer("Afgørelse af 1. maj 2015.", "andet", False) == "ukendt"
        assert p.klassificer("Se Natur- og Miljøklagenævnets afgørelse af 1. maj 2015.", "", False) == "praksis"

    def test_samme_sag(self):
        a = _m("a", "2020-01-01", ["18/1"], "Støj fra vindmølle ved Hvidbjergvej 12")
        assert p.samme_sag(a, _m("b", "2018-01-01", ["18/1"]))
        assert p.samme_sag(a, _m("b", "2018-01-01", ["17/9"], "Støj fra vindmølle ved Hvidbjergvej 12, påbud"))
        assert not p.samme_sag(a, _m("b", "2018-01-01", ["17/9"], "Udledning af spildevand til Gudenåen"))

    def test_saetning_og_sektion(self):
        t = "Indledning.\n3. Nævnets bemærkninger\nNævnet henviser til praksis. Se NMK-10-00116 om udledning. Slut."
        i = t.find("NMK-10-00116")
        assert p.saetning(t, i, 12) == "Se NMK-10-00116 om udledning."
        assert p.sektion_ved(p.sektioner_med_offset(t), i) == "naevnets_vurdering"
        t2 = "Indledning. Det følger af praksis, jf. nævnets afgørelse af 1. maj 2015 i sag nr. 18/1, at X. Næste."
        i2 = t2.find("afgørelse af 1. maj 2015")
        assert p.saetning(t2, i2, 24) == "Det følger af praksis, jf. nævnets afgørelse af 1. maj 2015 i sag nr. 18/1, at X."


class TestScore:
    def test_find_og_beregn(self):
        meta = {k: _m(k, d, titel=t) for k, d, t in [
            ("x", "2012-01-01", "Udledning af tagvand til Gudenåen"), ("a", "2014-01-01", "Støj fra kirkegård"),
            ("b", "2015-06-01", "Vindmøller ved Thy"), ("c", "2016-03-01", "Råstofgrav i Hedensted"),
            ("d", "2017-03-01", "Husdyrbrug i Skive")]}
        meta["d"]["afgjort_af"] = "naevnet"
        tekster = {k: f"3. Nævnets bemærkninger\nDet følger af praksis, jf. NMK-10-00001, at ... " for k in "abc"}
        cit = [{"fra": k, "cid": f"c{k}", "raw": "NMK-10-00001", "uddrag": "", "intern": True, "til": "x", "bjnr": None,
                "bdato": "2012-01-01", "budsteder": None} for k in "abc"]
        # en henvisning kun med dato, der entydigt rammer d's dato
        tekster["a"] += "Klager har henvist til Natur- og Miljøklagenævnets afgørelse af 1. marts 2017."
        cit.append({"fra": "a", "cid": "cd", "raw": "Natur- og Miljøklagenævnets afgørelse af 1. marts 2017", "uddrag": "",
                    "intern": False, "til": "ref:NMKN:2017-03-01", "bjnr": None, "bdato": "2017-03-01", "budsteder": "NMKN"})
        henv, datomatch, kat = p.find_henvisninger(meta, tekster, cit, [])
        assert kat["ca"] == kat["cb"] == "praksis"
        assert datomatch == {"cd": "d"} and kat["cd"] == "sagshistorik"  # d er senere end a: ikke præcedens
        res = p.beregn(meta, henv)
        assert res["x"]["principiel_niveau"] == "principiel" and res["x"]["citeret_af_praksis"] == 3
        assert res["x"]["citeret_fra_aar"] == "2014" and res["x"]["citeret_til_aar"] == "2016"
        assert "henvist til af 3 senere afgørelser" in res["x"]["principiel_begrundelse"][0]
        assert res["d"]["principiel_niveau"] == "mulig"  # kun signalet: afgjort af nævnet

    def test_vaelg_kandidat(self):
        k = [_m("a", "2008-03-26", ["MKN-104-00120"], "Møbjerg Dambrug, påbud"), _m("b", "2008-03-26", ["MKN-1-2"], "Støj fra smedje")]
        assert p.vaelg_kandidat(k, "jf. afgørelse af 26. marts 2008 (j.nr. MKN-104-00120)") == "a"
        assert p.vaelg_kandidat(k, "afgørelse af 26. marts 2008 om Møbjerg Dambrug og påbud") == "a"
        assert p.vaelg_kandidat(k, "afgørelse af 26. marts 2008") is None
        assert p.vaelg_kandidat(k[:1], "hvad som helst") == "a"
        dub = [_m("z2", "2021-12-14", ["21/05337 og 21/05338"]), _m("z1", "2021-12-14", ["21/05337 og 21/05338"], "… Verserende retssag")]
        assert p.vaelg_kandidat(dub, "afgørelse af 14. december 2021") == "z1"
        assert p.jnr_set(["18/05348 (tidl.: NMK-10-01054)"]) >= {"18/05348", "NMK-10-01054"}

    def test_pagerank(self):
        pr = p.pagerank({("a", "x"): 1.0, ("b", "x"): 1.0, ("x", "y"): 1.0})
        assert pr["x"] > pr["a"] and pr["y"] > pr["a"]
