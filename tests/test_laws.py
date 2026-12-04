import pytest

from mfkn_graph.extract.laws import extract_laws, normalize_retsakt
from mfkn_graph.models import bestemmelse_key
from mfkn_graph.parse import Afsnit, ParsedDoc, parse_body


def doc(*afsnit: str, fodnoter: dict[int, str] | None = None) -> ParsedDoc:
    return ParsedDoc(afsnit=[Afsnit("p", t) for t in afsnit], fodnoter=fodnoter or {})


def intro(x: str) -> ParsedDoc:
    return doc(f"Miljø- og Fødevareklagenævnet har truffet afgørelse efter {x}")


def hj(x: str):
    return [(h.retsakt_key, h.paragraf, h.stk, h.nr) for h in extract_laws(intro(x))[0]]


def best(d: ParsedDoc):
    return {(b.retsakt_key, b.paragraf): b for b in extract_laws(d)[1]}


def fx(sample_rulings, jnr):
    for r in sample_rulings:
        if jnr in (r.get("jnr") or []):
            return parse_body(r["body"])
    raise KeyError(jnr)


# ---------------------------------------------------------------- fixtures

def test_fixture_havmiljo_hjemmel(sample_rulings):
    h, b, r, u = extract_laws(fx(sample_rulings, "23/04985"))
    assert [(x.retsakt_key, x.paragraf, x.stk, x.nr) for x in h] == [
        ("havmiljøloven", "26", None, None),
        ("havmiljøloven", "51", "1", "1"),
    ]
    assert h[0].raw == "havmiljølovens § 26"
    bk = {(x.retsakt_key, x.paragraf): x for x in b}
    assert bk[("havmiljøloven", "26")].antal >= 4
    assert "1" in bk[("havmiljøloven", "26")].stk
    assert bk[("klapbekendtgørelsen", "7")].stk[:1] == ["1"]
    assert bk[("indsatsbekendtgørelsen", "8")].antal >= 4
    assert ("mfkn-loven", "17") in bk and ("gebyrbekendtgørelsen", "2") in bk
    assert ("vandrammedirektivet", "art. 4") in bk
    assert all(len(x.uddrag) <= 300 for x in b)


def test_fixture_havmiljo_udgaver(sample_rulings):
    u = {x.key: x for x in extract_laws(fx(sample_rulings, "23/04985"))[3]}
    x = u["LBK-147-2024"]
    assert (x.type, x.nummer, x.dato, x.retsakt_key, x.fodnote) == ("LBK", "147", "2024-02-19", "havmiljøloven", 1)
    assert x.titel == "om beskyttelse af havmiljøet"
    lov = u["LOV-1715-2016"]  # kun første udgave ("som senest ændret ved ..." ignoreres)
    assert lov.retsakt_key == "mfkn-loven" and lov.dato == "2016-12-27"
    assert "LOV-640-2024" not in u
    bek = u["BEK-132-2017"]
    assert bek.type == "BEK" and bek.retsakt_key == "gebyrbekendtgørelsen"
    assert bek.titel.endswith("Miljø- og Fødevareklagenævnet mv.")
    assert u["BEK-797-2023"].retsakt_key == "indsatsbekendtgørelsen"


def test_fixture_eu_udgave(sample_rulings):
    u = {x.key: x for x in extract_laws(fx(sample_rulings, "26/09159"))[3]}
    d = u["DIR-2000/60/EF"]
    assert d.type == "DIR" and d.dato == "2000-10-23" and d.retsakt_key == "vandrammedirektivet"
    assert "DIR-2026/805/EU" not in u  # senere ændring ignoreres
    assert u["LBK-4-2023"].retsakt_key == "miljøvurderingsloven"
    assert u["LBK-842-2026"].retsakt_key == "miljøbeskyttelsesloven"


def test_fixture_tom_hjemmel_samlet(sample_rulings):
    h, b, r, u = extract_laws(fx(sample_rulings, "18/05061"))
    assert [(x.retsakt_key, x.paragraf) for x in h] == [
        ("miljøvurderingsloven", "2"), ("miljøvurderingsloven", "49"),
        ("havmiljøloven", "26"), ("havmiljøloven", "51"),
    ]
    keys = {x.key for x in r}
    assert {"miljøvurderingsloven", "havmiljøloven", "klapbekendtgørelsen"} <= keys
    u = {x.key: x for x in u}
    assert u["BEK-516-2020"].retsakt_key == "klapbekendtgørelsen"
    assert u["LBK-1165-2019"].retsakt_key == "havmiljøloven"  # trods tastefejl "s5. november"


def test_fixture_mangler_paragraftegn(sample_rulings):
    h = extract_laws(fx(sample_rulings, "24/02921"))[0]
    assert [(x.retsakt_key, x.paragraf, x.stk) for x in h] == [
        ("miljøbeskyttelsesloven", "42", "1"), ("miljøbeskyttelsesloven", "91", "1"),
    ]


def test_fixture_gamle_afgoerelser_har_ingen_hjemmel(sample_rulings):
    for r in sample_rulings:
        if r["date"] < "2005-12-31":
            assert extract_laws(parse_body(r["body"]))[0] == []


def test_alle_fixtures_koerer(sample_rulings):
    for r in sample_rulings:
        h, b, rs, u = extract_laws(parse_body(r["body"]))
        for x in b:
            assert x.antal >= 1 and len(x.uddrag) <= 300 and x.retsakt_key


# ---------------------------------------------------------------- hjemmel (syntetisk)

def test_hjemmel_jf_arver():
    assert hj("havmiljølovens § 26, jf. § 51, stk. 1, nr. 1. [1]") == [
        ("havmiljøloven", "26", None, None), ("havmiljøloven", "51", "1", "1")]


def test_hjemmel_flere_retsakter_og_fodnotemarkoerer():
    assert hj("husdyrgødningsbekendtgørelsens § 35, [1] jf. husdyrbruglovens § 76, stk. 1 [2] og "
              "miljøbeskyttelseslovens § 37, stk. 1, jf. miljøbeskyttelseslovens § 91, stk. 1.") == [
        ("husdyrgødningsbekendtgørelsen", "35", None, None),
        ("husdyrgødningsbekendtgørelsen", "76", "1", None) if False else ("husdyrbrugloven", "76", "1", None),
        ("miljøbeskyttelsesloven", "37", "1", None),
        ("miljøbeskyttelsesloven", "91", "1", None),
    ]


def test_hjemmel_uden_paragraftegn():
    assert hj("miljøbeskyttelseslovens § 42, stk. 1, jf. 91, stk. 1.") == [
        ("miljøbeskyttelsesloven", "42", "1", None), ("miljøbeskyttelsesloven", "91", "1", None)]


def test_hjemmel_miljovurdering_naturbeskyttelse():
    assert hj("miljøvurderingslovens § 10, jf. § 48, stk. 1, [1] jf. naturbeskyttelseslovens § 43.") == [
        ("miljøvurderingsloven", "10", None, None), ("miljøvurderingsloven", "48", "1", None),
        ("naturbeskyttelsesloven", "43", None, None)]


def test_hjemmel_bogstavparagraf_og_flere_paragraffer():
    assert hj("miljøbeskyttelseslovens § 24 a, stk. 2.") == [("miljøbeskyttelsesloven", "24 a", "2", None)]
    assert hj("planlovens §§ 19 og 20.") == [("planloven", "19", None, None), ("planloven", "20", None, None)]


def test_hjemmel_ingen_saetning():
    assert extract_laws(doc("Naturklagenævnet har truffet afgørelse om noget. § 5 i planloven."))[0] == []
    assert extract_laws(doc())[0] == []


# ---------------------------------------------------------------- bestemmelser (syntetisk)

def test_best_praefiks_og_aggregering():
    b = best(doc("Efter miljøbeskyttelseslovens § 19, stk. 1, og senere igen § 19, stk. 2 samt "
                 "miljøbeskyttelseslovens § 19, stk. 1."))
    x = b[("miljøbeskyttelsesloven", "19")]
    assert x.antal == 3 and x.stk == ["1", "2"]


def test_best_bogstav_paragraf():
    b = best(doc("Jf. miljøbeskyttelseslovens § 24a og § 24 a samt § 24 b."))
    assert b[("miljøbeskyttelsesloven", "24 a")].antal == 2
    assert ("miljøbeskyttelsesloven", "24 b") in b


def test_best_flere_paragraffer_og_interval():
    b = best(doc("Det følger af planlovens §§ 19 og 20 og §§ 33-35."))
    assert {p for (_k, p) in b} == {"19", "20", "33", "34", "35"}
    b = best(doc("Se planlovens §§ 1-40."))
    assert {p for (_k, p) in b} == {"1", "40"}  # intervaller > 10 foldes ikke ud
    b = best(doc("Se planlovens §§ 19, 20 og 21."))
    assert {p for (_k, p) in b} == {"19", "20", "21"}


def test_best_stk_interval_og_liste():
    b = best(doc("Efter havmiljølovens § 26, stk. 1-3, og § 27, stk. 1 og 2."))
    assert b[("havmiljøloven", "26")].stk == ["1", "2", "3"]
    assert b[("havmiljøloven", "27")].stk == ["1", "2"]


def test_best_retsakt_bagefter():
    b = best(doc("Jf. § 17, stk. 1, i lov om Miljø- og Fødevareklagenævnet og § 8 i lov om "
                 "Miljø- og Fødevareklagenævnet samt § 2, stk. 6 i gebyrbekendtgørelsen."))
    assert b[("mfkn-loven", "17")].stk == ["1"]
    assert ("mfkn-loven", "8") in b
    assert b[("gebyrbekendtgørelsen", "2")].stk == ["6"]


def test_best_bagudtildeling_kaede():
    b = best(doc("Efter § 26 og § 27 i havmiljøloven."))
    assert ("havmiljøloven", "26") in b and ("havmiljøloven", "27") in b


def test_best_arver_og_samme_lov():
    b = best(doc("Efter planlovens § 5 b, jf. § 11 a, og samme lovs § 12 gælder det."))
    assert {p for (_k, p) in b} == {"5 b", "11 a", "12"}
    assert all(k == "planloven" for (k, _p) in b)


def test_best_ukendt_retsakt_springes_over():
    assert best(doc("Efter § 5 gælder reglerne. Jf. § 7, stk. 2.")) == {}


def test_best_arver_kun_i_samme_afsnit():
    b = best(doc("Efter planlovens § 5 gælder det.", "Efter § 7 gælder det."))
    assert ("planloven", "5") in b and not any(p == "7" for (_k, p) in b)


def test_best_demonstrativ_laenger_tilbage():
    d = doc("Klapbekendtgørelsen er udstedt med hjemmel i havmiljøloven.",
            "Det følger af bekendtgørelsens § 7, stk. 1, at ...")
    assert ("klapbekendtgørelsen", "7") in best(d)


def test_best_sammensat_ord_springes():
    assert best(doc("En § 25-tilladelse og et § 3-område er omfattet.")) == {}


def test_best_fodnotemarkoerer_ignoreres():
    b = best(doc("Efter miljøbeskyttelseslovens § 19 [3] og § 20, stk. 1 [4] gælder det."))
    assert ("miljøbeskyttelsesloven", "19") in b and ("miljøbeskyttelsesloven", "20") in b


def test_best_eu_artikler():
    d = doc("Efter artikel 6, stk. 3, i habitatdirektivet og habitatdirektivets artikel 6, stk. 4 samt "
            "Rådets direktiv 92/43/EØF artikel 12.")
    b = best(d)
    assert b[("habitatdirektivet", "art. 6")].stk == ["3", "4"]
    assert b[("habitatdirektivet", "art. 6")].antal == 2
    assert ("habitatdirektivet", "art. 12") in b
    assert bestemmelse_key("habitatdirektivet", "art. 6") == "habitatdirektivet art. 6"


def test_best_artikel_uden_retsakt_springes():
    assert best(doc("Efter artikel 6 gælder noget.")) == {}


def test_best_uddrag_max_300():
    lang = "ord " * 200 + "miljøbeskyttelseslovens § 19, stk. 1, " + "ord " * 200
    b = best(doc(lang))
    u = b[("miljøbeskyttelsesloven", "19")].uddrag
    assert 0 < len(u) <= 300 and "§ 19" in u


# ---------------------------------------------------------------- retsakter

def test_retsakter_antal_og_typer():
    r = {x.key: x for x in extract_laws(doc(
        "Vandrammedirektivet og VVM-direktivet. Habitatbekendtgørelsen, planloven og forvaltningsloven. "
        "Planloven igen. Direktiv 2011/92/EU og Rådets direktiv 92/43/EØF.",
        "Jf. lov om miljøvurdering af planer og programmer og af konkrete projekter (VVM)."))[2]}
    assert r["planloven"].antal == 2 and r["planloven"].type == "lov"
    assert r["vandrammedirektivet"].type == "direktiv" and r["vandrammedirektivet"].navn == "Vandrammedirektivet"
    assert r["vvm-direktivet"].antal == 2 and r["vvm-direktivet"].navn == "VVM-direktivet"
    assert r["habitatdirektivet"].antal == 1
    assert r["habitatbekendtgørelsen"].type == "bekendtgoerelse"
    assert r["forvaltningsloven"].antal == 1
    assert r["miljøvurderingsloven"].antal == 1


def test_retsakter_stoej_filtreres():
    keys = {x.key for x in extract_laws(doc(
        "Lovbekendtgørelsen og ændringsloven. Denne lov og loven og bekendtgørelsen. EU-direktiv."))[2]}
    assert keys == set()


# ---------------------------------------------------------------- udgaver (syntetisk)

def test_udgave_lov_med_senest_aendret():
    u = extract_laws(doc(fodnoter={2: "Lov nr. 1715 af 27. december 2016 om Miljø- og Fødevareklagenævnet som "
                                      "senest ændret ved lov nr. 640 af 11. juni 2024 om ændring af lov."}))[3]
    assert len(u) == 1
    assert (u[0].key, u[0].type, u[0].nummer, u[0].dato, u[0].fodnote) == ("LOV-1715-2016", "LOV", "1715", "2016-12-27", 2)
    assert u[0].titel == "om Miljø- og Fødevareklagenævnet"


@pytest.mark.parametrize("txt,key,typ,dato,rk", [
    ("Bekendtgørelse nr. 516 af 23. april 2020 om bypass, nyttiggørelse og klapning af optaget havbundsmateriale.",
     "BEK-516-2020", "BEK", "2020-04-23", "klapbekendtgørelsen"),
    ("Bekendtgørelsen nr. 449 af 11. april 2019 om indsatsprogrammer for vandområdedistrikter.",
     "BEK-449-2019", "BEK", "2019-04-11", "indsatsbekendtgørelsen"),
    ("Lovbekendtgørelse nr. 973 af 25. juni 2020 om miljøvurdering af planer og programmer og af konkrete projekter (VVM).",
     "LBK-973-2020", "LBK", "2020-06-25", "miljøvurderingsloven"),
    ("Lovbekendtgørelse nr. 1093 af 11. oktober 2024 om miljøbeskyttelse", "LBK-1093-2024", "LBK", "2024-10-11",
     "miljøbeskyttelsesloven"),
    ("Europa-Parlamentets og Rådets direktiv 2011/92/EU af 13. december 2011 om vurdering af visse offentlige og "
     "private projekters indvirkning på miljøet.", "DIR-2011/92/EU", "DIR", "2011-12-13", "vvm-direktivet"),
    ("Rådets direktiv 92/43/EØF af 21. maj 1992 om bevarelse af naturtyper.", "DIR-92/43/EØF", "DIR", "1992-05-21",
     "habitatdirektivet"),
    ("Direktiv 2006/118 af 12. december 2006 fastsætter ...", "DIR-2006/118/EF", "DIR", "2006-12-12",
     "grundvandsdirektivet"),
])
def test_udgave_typer(txt, key, typ, dato, rk):
    u = extract_laws(doc(fodnoter={5: txt}))[3]
    assert len(u) == 1
    assert (u[0].key, u[0].type, u[0].dato, u[0].retsakt_key, u[0].fodnote) == (key, typ, dato, rk, 5)


def test_udgave_vejledning_og_ikke_udgave():
    u = extract_laws(doc(fodnoter={
        1: "Vejledning nr. 9093 af 21. februar 2024 om miljøvurdering af planer og programmer.",
        2: "Link til MiljøGIS: https://miljoegis.mim.dk/",
        3: "Sagsnr. 24/11272."}))[3]
    assert [(x.key, x.type, x.retsakt_key) for x in u] == [("VEJ-9093-2024", "VEJ", None)]


def test_udgave_danske_maaneder():
    for i, m in enumerate(["januar", "februar", "marts", "april", "maj", "juni", "juli", "august", "september",
                           "oktober", "november", "december"], start=1):
        u = extract_laws(doc(fodnoter={1: f"Bekendtgørelse nr. 1 af 3. {m} 2020 om affald."}))[3]
        assert u[0].dato == f"2020-{i:02d}-03"


# ---------------------------------------------------------------- normalize_retsakt

@pytest.mark.parametrize("navn,forventet", [
    ("miljøbeskyttelseslovens", ("miljøbeskyttelsesloven", "Miljøbeskyttelsesloven", "lov")),
    ("Havmiljølovens", ("havmiljøloven", "Havmiljøloven", "lov")),
    ("habitatbekendtgørelsens", ("habitatbekendtgørelsen", "Habitatbekendtgørelsen", "bekendtgoerelse")),
    ("VVM-loven", ("miljøvurderingsloven", "Miljøvurderingsloven", "lov")),
    ("lov om miljøvurdering af planer og programmer og af konkrete projekter (VVM)",
     ("miljøvurderingsloven", "Miljøvurderingsloven", "lov")),
    ("lov om Miljø- og Fødevareklagenævnet", ("mfkn-loven", "Lov om Miljø- og Fødevareklagenævnet", "lov")),
    ("VVM-direktivets", ("vvm-direktivet", "VVM-direktivet", "direktiv")),
    ("direktiv 2011/92/EU", ("vvm-direktivet", "VVM-direktivet", "direktiv")),
    ("Rådets direktiv 85/337/EØF", ("vvm-direktivet", "VVM-direktivet", "direktiv")),
    ("2009/147/EF", ("fuglebeskyttelsesdirektivet", "Fuglebeskyttelsesdirektivet", "direktiv")),
    ("Århuskonventionen", ("århuskonventionen", "Århuskonventionen", "konvention")),
    ("fiskerilovens", ("fiskeriloven", "Fiskeriloven", "lov")),
    ("støjbekendtgørelsen", ("støjbekendtgørelsen", "Støjbekendtgørelsen", "bekendtgoerelse")),
])
def test_normalize_retsakt(navn, forventet):
    assert normalize_retsakt(navn) == forventet


@pytest.mark.parametrize("navn", ["", "lovens", "bekendtgørelsen", "Lovbekendtgørelsen", "hus", "samme lov"])
def test_normalize_retsakt_none(navn):
    assert normalize_retsakt(navn) is None


# ---------------------------------------------------------------- hjemmel: særtilfælde fra korpus

def test_hjemmel_fallback_via_foednotens_udgave():
    d = doc("Miljø- og Fødevareklagenævnet har truffet afgørelse efter § 42, jf. § 91, stk. 1. [1]",
            fodnoter={1: "Lovbekendtgørelse nr. 1093 af 11. oktober 2024 om miljøbeskyttelse"})
    assert [(h.retsakt_key, h.paragraf, h.stk) for h in extract_laws(d)[0]] == [
        ("miljøbeskyttelsesloven", "42", None), ("miljøbeskyttelsesloven", "91", "1")]


def test_hjemmel_aeldre_format_med_klistret_fodnote():
    d = doc("Natur- og Miljøklagenævnet har truffet afgørelse efter § 42 i lov om miljøbeskyttelse1.")
    assert [(h.retsakt_key, h.paragraf) for h in extract_laws(d)[0]] == [("miljøbeskyttelsesloven", "42")]


def test_hjemmel_herefter_i_senere_afsnit():
    d = doc("Nævnet traf den 5. november 2024 afgørelse om ikke medhold.", "Klager har anmodet om genoptagelse.",
            "Miljø- og Fødevareklagenævnet har herefter truffet afgørelse efter miljøvurderingslovens § 2, jf. § 49, stk. 1. [2]")
    assert [(h.retsakt_key, h.paragraf) for h in extract_laws(d)[0]] == [
        ("miljøvurderingsloven", "2"), ("miljøvurderingsloven", "49")]


def test_udgave_af_lov_om_normaliseres_til_lbk():
    u = extract_laws(doc(fodnoter={1: "Bekendtgørelse nr. 1757 af 22. december 2006 af lov om miljøbeskyttelse"}))[3]
    assert (u[0].key, u[0].retsakt_key, u[0].titel) == ("LBK-1757-2006", "miljøbeskyttelsesloven", "om miljøbeskyttelse")


def test_retsakt_afstavningsartefakt():
    assert normalize_retsakt("miljøbeskyttel-sesloven")[0] == "miljøbeskyttelsesloven"
    assert normalize_retsakt("vandramme-direktivet")[0] == "vandrammedirektivet"
