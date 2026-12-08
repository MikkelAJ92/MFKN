"""Statisk viewer: eksportmodel og filer (uden Neo4j)."""
import json

from mfkn_graph.viewer import eksport as E


def _rader():
    afg = [dict(id=f"a{n}", jnr=[f"J-{n}"], dato=f"201{n}-01-01", titel=f"Sag {n}", niveau="principiel" if n == 1 else None,
                score=3.0 if n == 1 else 0, begrundelse=["henvist til af 1"] if n == 1 else None, resume=f"Resumé {n}",
                projekttype=None, aendres=False, aendres_begr=None, naevn=True, domstol=None,
                udfald=["Stadfæstelse"], lovomr=["Miljøbeskyttelsesloven"], emner=["støj"], myndighed=[], kommuner=[])
           for n in (1, 2, 3)]
    best = [dict(key="miljøbeskyttelsesloven § 42", label="miljøbeskyttelsesloven § 42", retsakt="miljøbeskyttelsesloven",
                 henv=["a1", "a2"], hj=["a2"], pl=["pl-x-1"])]
    rs = [dict(afg="a1", id="a1#rs1", s="Spm", sv="Svar", u="Udsagn 1", c="Citat", v=True, t="skoen", w="central",
               b=["miljøbeskyttelsesloven § 42"]),
          dict(afg="a2", id="a2#rs1", s="Spm2", sv="Svar2", u="Udsagn 2", c=None, v=False, t="proces", w="sekundaer", b=[])]
    cit = [dict(fra="a2", til="a1", ref=None, label="Afgoerelse", kat="praksis", uddrag="jf. J-1", raw=None, dato=None,
                udsteder=None),
           dict(fra="a3", til=None, ref="NMK-34-00617", label="ReferenceAfgoerelse", kat="ukendt", uddrag=None,
                raw="NMK-34-00617", dato=None, udsteder="NMKN"),
           dict(fra="a3", til="a1", ref=None, label="Afgoerelse", kat="sagshistorik", uddrag=None, raw=None, dato=None,
                udsteder=None)]
    pl = [dict(id="pl-x-1", titel="Linje", styrke="fast_praksis", fra="2011-01-01", til="2012-01-01", senest="2012-01-01",
               akt="gaeldende", akt_begr=None, advarsler=["Ikke bekræftet i over 10 år"], lovskift_efter=[], antal=2,
               gp="Regel [12345678-1234-1234-1234-123456789abc#rs1] gælder.", udv=None, dublet_af=None,
               gruppe="bestemmelse:miljøbeskyttelsesloven § 42", vedr=["miljøbeskyttelsesloven § 42", "emne:støj"],
               udsagn=[["a2", "stoettende", "a2#rs1"], ["a1", "ledende", "a1#rs1"]], ov=[])]
    return {"afg": afg, "best": best, "rs": rs, "cit": cit, "ref": [], "pl": pl}


def test_byg_indeks_og_detaljer():
    m = E.byg(_rader(), eksporteret="nu")
    ix = m["indeks"]
    assert [r[1] for r in ix["afg"]] == ["J-1", "J-2", "J-3"] and ix["afg"][0][6] == 0
    assert ix["pl"][0][2] == 0 and ix["pl"][0][7] == 1 and ix["pl"][0][10] == "Regel gælder."  # id-henvisning fjernet
    assert ix["best"][0][2:4] == [2, 1]
    assert ix["ekstern"] == [["NMK-34-00617", "NMK-34-00617", None, "NMKN", -1, 0, 1]]
    a = {i: d for sp in m["a"].values() for i, d in sp.items()}
    assert a[1]["ud"] == [[0, 0, "jf. J-1"]]
    assert sorted(a[0]["ind"]) == [[1, 0, "jf. J-1"], [2, 3, None]]
    assert a[2]["ud"][0][0] == -1  # ekstern sag nr. 0
    assert a[0]["rs"][0]["b"] == [0] and a[0]["principiel"] == ["henvist til af 1"]
    assert a[1]["best"] == [[0, 1]] and a[0]["pl"] == [[0, 0]]
    p = next(iter(m["p"].values()))[0]
    assert [u[0] for u in p["udsagn"]] == [0, 1] and p["udsagn"][0][1:] == [0, 1, "Udsagn 1"]
    assert p["best"] == [0] and p["emner"] == ["støj"] and p["lovskift"][0][0] == "1992-01-01"
    assert m["fuld"]["afg"][0].startswith("Resumé 1 støj Spm Udsagn 1") and m["fuld"]["pl"] == ["Regel gælder. støj"]
    b = next(iter(m["b"].values()))[0]
    assert b["afg"] == [[0, 0], [1, 1]] and b["pl"] == [0]


def test_skriv_side(tmp_path):
    stats = E.skriv(E.byg(_rader(), eksporteret="nu"), tmp_path / "v")
    assert (tmp_path / "v" / "index.html").exists() and (tmp_path / "v" / "app.js").exists()
    t = (tmp_path / "v" / "data" / "indeks.js").read_text(encoding="utf-8")
    assert t.startswith('MFKN.data("indeks",')
    assert json.loads(t[len('MFKN.data("indeks",'):-3])["eksporteret"] == "nu"
    assert stats["datafiler"] == 2 + sum(E.SPANDE.values())
    ft = (tmp_path / "v" / "data" / "fuldtekst.js").read_text(encoding="utf-8")
    assert ft.startswith('MFKN.data("fuldtekst",') and "Resumé 2" in ft
    sp = E.spand("a1", E.SPANDE["a"])
    t = (tmp_path / "v" / "data" / "a" / f"{sp:02d}.js").read_text(encoding="utf-8")
    assert '"0":' in t and "Resumé 1" in t


def test_lovorden_sorterer_efter_lov_og_paragraf():
    def b(key, rk, navn, typ):
        return {"key": key, "retsakt": rk, "retsakt_navn": navn, "retsakt_type": typ}
    mbl = ("miljøbeskyttelsesloven", "Miljøbeskyttelsesloven", "lov")
    rader = [b("miljøbeskyttelsesloven § 42", *mbl), b("habitatdirektivet art. 6", "habitatdirektivet", "Habitatdirektivet", "direktiv"),
             b("miljøbeskyttelsesloven § 19 a", *mbl), b("affaldsbekendtgørelsen § 4", "affaldsbekendtgørelsen", "Affaldsbekendtgørelsen", "bekendtgoerelse"),
             b("miljøbeskyttelsesloven bilag 1", *mbl), b("miljøbeskyttelsesloven § 5", *mbl), b("miljøbeskyttelsesloven § 19", *mbl),
             b("affaldsloven § 2", "affaldsloven", "Affaldsloven", "lov")]
    assert [r["key"] for r in sorted(rader, key=E.lovorden)] == [
        "affaldsloven § 2", "miljøbeskyttelsesloven § 5", "miljøbeskyttelsesloven § 19", "miljøbeskyttelsesloven § 19 a",
        "miljøbeskyttelsesloven § 42", "miljøbeskyttelsesloven bilag 1", "affaldsbekendtgørelsen § 4", "habitatdirektivet art. 6"]


def test_naboer_beregn():
    import numpy as np
    from mfkn_graph.viewer import naboer as N
    afg_vec = N.afg_vektorer(
        [{"a": "a1", "e": [1, 0, 0]}, {"a": "a1", "e": [1, 0.1, 0]}, {"a": "a2", "e": [0.95, 0.2, 0]}, {"a": "a3", "e": [0, 0, 1]}],
        [{"a": "a2", "e": [1, 0, 0]}])
    assert abs(float(np.linalg.norm(afg_vec["a1"])) - 1) < 1e-6
    r = N.beregn(["a1", "a2", "a3", "a4"], ["p1", "p2"], afg_vec, {"p1": [2, 0, 0], "p2": [0, 0, 3]})
    assert [j for j, _ in r["afg"][0][0]] == [1]          # a1 ligner a2, ikke sig selv eller a3
    assert r["afg"][0][1][0][0] == 0 and r["afg"][2][1][0] == [1, 100]  # tværs: a3 -> p2
    assert r["afg"][3] == [[], []]                         # uden vektor
    assert r["pl"][0][0] == [] and [j for j, _ in r["pl"][0][1]] == [0, 1]


def test_begrundelse_tekst_og_pakning():
    from mfkn_graph.viewer import begrundelse as B

    html = ("<h2>1. Sagens oplysninger</h2><p>Kommunen gav tilladelse.</p>"
            "<h2>2. Nævnets bemærkninger</h2><p>Nævnet finder, at overløbet kræver tilladelse.[1]</p>"
            "<h2>3. Nævnets afgørelse</h2><p>Afgørelsen stadfæstes.</p>")
    t, kun = B.tekst(html)
    assert kun
    assert "Kommunen gav" not in t
    assert "## 2. Nævnets bemærkninger" in t and "kræver tilladelse." in t and "[1]" not in t
    assert "Afgørelsen stadfæstes." in t
    t2, kun2 = B.tekst("<p>En kort afgørelse uden overskrifter.</p>")
    assert not kun2 and "kort afgørelse" in t2
    d = {3: [t, 1]}
    assert B.pak_ud(B.pak(d)) == {"3": [t, 1]}
