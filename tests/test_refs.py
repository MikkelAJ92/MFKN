import pytest

from mfkn_graph.extract.refs import extract_refs
from mfkn_graph.parse import Afsnit, ParsedDoc, parse_body


def doc(*afsnit: str, fodnoter: dict[int, str] | None = None) -> ParsedDoc:
    return ParsedDoc(afsnit=[Afsnit("p", t) for t in afsnit], fodnoter=fodnoter or {})


def fx(sample_rulings, jnr):
    for r in sample_rulings:
        if jnr in (r.get("jnr") or []):
            return parse_body(r["body"]), r["jnr"]
    raise KeyError(jnr)


def D(*a, fodnoter=None):
    return {x.key: x for x in extract_refs(doc(*a, fodnoter=fodnoter), [])[0]}


def A(*a, egne=(), fodnoter=None):
    return {x.key: x for x in extract_refs(doc(*a, fodnoter=fodnoter), list(egne))[1]}


# ---------------------------------------------------------------- fixtures

def test_fixture_eu_domme(sample_rulings):
    d, jnr = fx(sample_rulings, "23/04985")
    domme = {x.key: x for x in extract_refs(d, jnr)[0]}
    assert {"EU:C-461/13", "EU:C-535/18", "EU:C-525/20"} <= set(domme)
    w = domme["EU:C-461/13"]
    assert (w.domstol, w.sagsnr, w.dato, w.navn, w.praemis) == ("EU-Domstolen", "C-461/13", "2015-07-01", "Weser", "50 og 69")
    n = domme["EU:C-535/18"]
    assert n.dato == "2020-05-28" and n.navn == "Land Nordrhein-Westfalen"
    for p in ("94-96", "100, 101 og 108", "110", "118"):  # fodnote 19, 20, 22, 23 slås sammen
        assert p in n.praemis
    assert all(len(x.uddrag) <= 300 for x in domme.values())


def test_fixture_afgoerelsesreferencer(sample_rulings):
    d, jnr = fx(sample_rulings, "26/09159")
    af = {x.key: x for x in extract_refs(d, jnr)[1]}
    assert af["jnr:NMK-34-00617"].udsteder == "NMKN"
    assert af["jnr:18/05071"].udsteder == "MFKN"
    assert "jnr:26/09159" not in af


def test_fixture_foednote_med_afgoerelse_og_dato(sample_rulings):
    d, jnr = fx(sample_rulings, "26/05746")
    af = {x.key: x for x in extract_refs(d, jnr)[1]}
    assert af["jnr:26/02220"].dato == "2026-04-28" and af["jnr:26/02220"].udsteder == "MFKN"
    assert "jnr:26/02616" in af
    assert "jnr:26/05746" not in af


def test_fixture_egne_jnr_udelukkes(sample_rulings):
    d, jnr = fx(sample_rulings, "24/02921")
    med = {x.key for x in extract_refs(d, [])[1]}
    uden = {x.key for x in extract_refs(d, jnr + ["NMK-10-01141"])[1]}
    assert "jnr:NMK-10-01141" in med and "jnr:NMK-10-01141" not in uden
    assert "jnr:NMK-10-00310" in uden and "jnr:22/07829" in uden


def test_fixture_gammel_naevnsafgoerelse(sample_rulings):
    for r in sample_rulings:
        if r["date"].startswith("1997"):
            af = {x.key: x for x in extract_refs(parse_body(r["body"]), r.get("jnr") or [])[1]}
            assert "ref:NKN:1995-09-21" in af or any(x.udsteder == "NKN" for x in af.values())


def test_alle_fixtures_koerer(sample_rulings):
    for r in sample_rulings:
        extract_refs(parse_body(r["body"]), r.get("jnr") or [])


# ---------------------------------------------------------------- domme (syntetisk)

def test_eu_dom_forskellige_former():
    d = D("EU-Domstolens dom af 1. juli 2015, sag C-461/13, Weser, præmis 50 og 69.")
    assert d["EU:C-461/13"].praemis == "50 og 69"
    d = D("Domstolens dom i forenede sager C-293/12 og C-594/12, Digital Rights Ireland, præmis 38.")
    assert set(d) == {"EU:C-293/12", "EU:C-594/12"}
    assert d["EU:C-594/12"].navn == "Digital Rights Ireland" and d["EU:C-594/12"].praemis == "38"
    d = D("Af EU-Domstolens dom i sag C‑127/02, Waddenzee, fremgår at ...")  # non-breaking hyphen
    assert "EU:C-127/02" in d and d["EU:C-127/02"].navn == "Waddenzee"
    d = D("Jf. EU-Domstolens dom i sag C-0461/2013.")
    assert "EU:C-461/13" in d and d["EU:C-461/13"].sagsnr == "C-461/13"


def test_eu_dom_navn_kun_hvis_navn():
    d = D("EU-Domstolens dom i sag C-461/13, at begrebet forringelse skal fortolkes.")
    assert d["EU:C-461/13"].navn is None


@pytest.mark.parametrize("txt", ["U 2015.123 H", "U.2015.123H", "UfR 2015.123 H", "U 2015.123/2 H"])
def test_ufr(txt):
    d = D(f"Højesteret afgjorde i {txt}, at ...")
    (x,) = [v for v in d.values() if v.ufr]
    assert x.domstol == "Højesteret"
    assert x.key == "UFR:" + ("U.2015.123/2H" if "/2" in txt else "U.2015.123H")
    assert x.ufr == x.key[4:]


def test_ufr_domstole():
    d = D("Se U 2010.1234 Ø og U 2011.55 V.")
    assert d["UFR:U.2010.1234Ø"].domstol == "Østre Landsret"
    assert d["UFR:U.2011.55V"].domstol == "Vestre Landsret"


def test_ufr_falsk_positiv():
    assert D("Se bilag U 2015 og kapitel 2015.123 om H.") == {}


def test_dansk_dom_hoejesteret():
    d = D("Højesterets dom af 12. maj 2020 i sag BS-12345/2019-HJR har fastslået ...")
    x = d["DK:Højesteret:2020-05-12:BS-12345/2019-HJR"]
    assert x.domstol == "Højesteret" and x.dato == "2020-05-12" and x.sagsnr == "BS-12345/2019-HJR"
    d = D("Østre Landsrets dom af 3. marts 2018 er indbragt.")
    assert "DK:Østre Landsret:2018-03-03" in d


# ---------------------------------------------------------------- afgørelsesreferencer (syntetisk)

def test_jnr_kraever_kontekst():
    assert A("Der er 15/20000 af stemmerne og datoen 12/12345 nævnes.") == {}
    a = A("Se nævnets afgørelse i sag 18/05061 om samme emne.")
    assert a["jnr:18/05061"].udsteder == "MFKN"


def test_nmk_og_gamle_jnr():
    a = A("Natur- og Miljøklagenævnets afgørelse af 3. maj 2014 (NMK-10-00123) og NMK-34-00456 samt sag 03-33/420-0225.")
    assert a["jnr:NMK-10-00123"].dato == "2014-05-03" and a["jnr:NMK-10-00123"].udsteder == "NMKN"
    assert a["jnr:NMK-34-00456"].udsteder == "NMKN"
    assert a["jnr:03-33/420-0225"].udsteder == "NKN"


def test_mfkn_afgoerelse_med_dato_og_sagsnr():
    a = A("Miljø- og Fødevareklagenævnets afgørelse af 12. maj 2020 i sag nr. 19/01234 er relevant.")
    x = a["jnr:19/01234"]
    assert (x.dato, x.udsteder) == ("2020-05-12", "MFKN")


def test_afgoerelse_uden_jnr_giver_ref_noegle():
    a = A("Naturklagenævnets afgørelse af 21. september 1995 fastslog at ...")
    x = a["ref:NKN:1995-09-21"]
    assert x.jnr is None and x.dato == "1995-09-21" and x.udsteder == "NKN"


def test_mad():
    a = A("Jf. MAD 2020.123 og MAD 2019.45.")
    assert set(a) == {"ref:MAD:2020.123", "ref:MAD:2019.45"}
    assert a["ref:MAD:2020.123"].jnr is None


def test_egne_jnr_og_fodnoter():
    a = A("Sagen 23/04985 vedrører klage.", egne=["23/04985"], fodnoter={1: "Se sagsnr. 23/04986."})
    assert set(a) == {"jnr:23/04986"}


def test_dedupe():
    a = A("Se sag 18/05061.", "Jf. sag 18/05061 igen.")
    assert len(a) == 1
