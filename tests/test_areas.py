from mfkn_graph.extract.areas import extract_kommuner, extract_omraader
from mfkn_graph.extract.authority import extract_paaklagede, resolve_kommune
from mfkn_graph.extract import vocab
from mfkn_graph.models import MyndighedRef, PaaklagetRef
from mfkn_graph.parse import Afsnit, ParsedDoc, parse_body


def mkdoc(*paras: str) -> ParsedDoc:
    doc = ParsedDoc()
    for p in paras:
        doc.afsnit.append(Afsnit("p", p))
    return doc


def keys(doc):
    return [o.key for o in extract_omraader(doc)]


def omr(doc):
    return {o.key: o for o in extract_omraader(doc)}


# --- områder: fixtures -----------------------------------------------------------

def test_klapning_skaelskoer(ruling_by_jnr):
    doc = parse_body(ruling_by_jnr["23/04985"]["body"])
    o = omr(doc)
    for k in ["natura2000:116", "natura2000:162", "habitatomraade:H143", "fuglebeskyttelsesomraade:F95",
              "fuglebeskyttelsesomraade:F96", "vandomraade:25", "vandomraade:206"]:
        assert k in o, k
    assert o["natura2000:162"].navn == "Skælskør Fjord og havet og kysten mellem Agersø og Glænø"
    assert o["natura2000:162"].type == "natura2000" and o["natura2000:162"].nr == "162"
    assert o["vandomraade:25"].navn == "Skælskør Fjord og Nor"
    assert o["vandomraade:206"].navn.startswith("Smålandsfarvandet")
    assert o["habitatomraade:H149"].nr == "H149"
    assert o["fuglebeskyttelsesomraade:F128"].navn == "Smålandsfarvandet"
    assert all(x.uddrag and len(x.uddrag) <= 300 for x in o.values())
    # ingen dubletter
    assert len(keys(doc)) == len(set(keys(doc)))


def test_vandomraade_157(ruling_by_jnr):
    o = omr(parse_body(ruling_by_jnr["24/11271"]["body"]))
    assert "vandomraade:157" in o
    assert o["vandomraade:157"].navn.startswith("Bjørnholms Bugt")
    assert [k for k in o if k.startswith("vandomraade")] == ["vandomraade:157"]


def test_koege_bugt(ruling_by_jnr):
    o = omr(parse_body(ruling_by_jnr["18/05061"]["body"]))
    assert o["vandomraade:201"].navn == "Køge Bugt"


def test_ingen_omraader_i_afgoerelse_uden(ruling_by_jnr):
    assert extract_omraader(parse_body(ruling_by_jnr["24/02921"]["body"])) == []


def test_gammel_habitatomraade(sample_rulings):
    r = [x for x in sample_rulings if x["date"].startswith("2005")][0]
    o = omr(parse_body(r["body"]))
    assert "habitatomraade:H103" in o and o["habitatomraade:H103"].navn == "Storelung"


# --- områder: syntetisk -------------------------------------------------------------

def test_opremsning_natura():
    doc = mkdoc("Projektet ligger nær Natura 2000-område nr. 116 og 162 og Natura 2000-områderne nr. 10, 11 og 12.")
    assert keys(doc) == ["natura2000:116", "natura2000:162", "natura2000:10", "natura2000:11", "natura2000:12"]
    assert all(o.navn is None for o in extract_omraader(doc))  # navn kun ved entydigt nummer


def test_natura_med_navn_og_habitat_fugl():
    doc = mkdoc(
        "Natura 2000-område nr. 162, Skælskør Fjord og havet og kysten mellem Agersø og Glænø, består af habitatområde H143 og fuglebeskyttelsesområde F95 og F96."
    )
    o = omr(doc)
    assert o["natura2000:162"].navn == "Skælskør Fjord og havet og kysten mellem Agersø og Glænø"
    assert set(o) == {"natura2000:162", "habitatomraade:H143", "fuglebeskyttelsesomraade:F95", "fuglebeskyttelsesomraade:F96"}
    assert o["habitatomraade:H143"].del_af == ["natura2000:162"]
    assert o["fuglebeskyttelsesomraade:F95"].del_af == ["natura2000:162"]
    assert o["fuglebeskyttelsesomraade:F96"].del_af == ["natura2000:162"]
    assert o["natura2000:162"].del_af == []


def test_habitat_nr_og_ramsar():
    doc = mkdoc("Habitatområde nr. 149 og Ramsarområde nr. 12 er berørt, samt habitatområderne H1, H2 og H3.")
    assert keys(doc) == ["habitatomraade:H149", "habitatomraade:H1", "habitatomraade:H2", "habitatomraade:H3", "ramsar:12"]


def test_vandomraade_navn_og_nummer():
    doc = mkdoc("Klappladsen ligger i vandområde 25 Skælskør Fjord og Nor, mens vandområde 157, Bjørnholms Bugt er et andet.")
    o = omr(doc)
    assert o["vandomraade:25"].navn == "Skælskør Fjord og Nor"
    assert o["vandomraade:157"].navn == "Bjørnholms Bugt"


def test_vandomraade_uden_nummer_og_vandomraadeplan_ignoreres():
    doc = mkdoc("Vandområdeplan 2021-2027 gælder for vandområdet. Vandområder er målsat. Vandområde Bjørnholms Bugt.")
    assert extract_omraader(doc) == []


def test_tal_med_enhed_er_ikke_omraade():
    doc = mkdoc("Natura 2000-område 50 meter fra anlægget og vandområde 2000 km.")
    assert extract_omraader(doc) == []


def test_navn_stopper_ved_naeste_omraade():
    doc = mkdoc("Habitatområde H78 Vadehavet og fuglebeskyttelsesområde F57, samt Ramsarområde R27 Vadehavet.")
    o = omr(doc)
    assert o["habitatomraade:H78"].navn == "Vadehavet"
    assert o["ramsar:27"].navn == "Vadehavet"


def test_hyppigste_navn_vinder():
    doc = mkdoc("Natura 2000-område nr. 14 Ålborg Bugt.", "Natura 2000-område nr. 14.", "Natura 2000-område nr. 14 Ålborg Bugt.")
    assert omr(doc)["natura2000:14"].navn == "Ålborg Bugt"


# --- kommuner ----------------------------------------------------------------------------

def _pk(navn_key, navn, typ="kommune"):
    return PaaklagetRef(myndighed=MyndighedRef(key=navn_key, navn=navn, type=typ), dato=None, emne=None)


def test_resolve_kommune():
    assert resolve_kommune("Frederikssund") == "Frederikssund"
    assert resolve_kommune("Hernings") == "Herning"
    assert resolve_kommune("horsens") == "Horsens"
    assert resolve_kommune("Bornholms") == "Bornholm"
    assert resolve_kommune("Københavns") == "København"
    assert resolve_kommune("Århus") == "Aarhus"
    assert resolve_kommune("Høje-Taastrup") == "Høje-Taastrup"
    assert resolve_kommune("Atlantis") is None
    assert resolve_kommune("Miljøstyrelsen") is None


def test_alle_98_kommuner_resolver():
    for k in vocab.KOMMUNER:
        assert resolve_kommune(k) == k


def test_kommuner_fra_paaklaget_og_titel(ruling_by_jnr):
    r = ruling_by_jnr["24/02921"]
    doc = parse_body(r["body"])
    pk = extract_paaklagede(doc, r["title"])
    assert extract_kommuner(doc, r["title"], pk) == ["Odense"]


def test_kommune_fra_titel_med_paaklaget_styrelse(ruling_by_jnr):
    r = ruling_by_jnr["18/05061"]
    doc = parse_body(r["body"])
    pk = extract_paaklagede(doc, r["title"])
    assert pk[0].myndighed.type == "styrelse"
    assert extract_kommuner(doc, r["title"], pk) == ["Køge"]


def test_frederikssund(ruling_by_jnr):
    # "Frederikssund Kommune"-lignende: kommune fra påklaget myndighed uden titel
    doc = mkdoc("Miljø- og Fødevareklagenævnet har truffet afgørelse efter § 42.")
    assert extract_kommuner(doc, "Stadfæstelse af påbud", [_pk("frederikssund kommune", "Frederikssund Kommune")]) == ["Frederikssund"]


def test_kommuner_officielle_navne():
    doc = mkdoc("Intro.")
    pk = [
        _pk("bornholms regionskommune", "Bornholms Regionskommune"),
        _pk("københavns kommune", "Københavns Kommune"),
        _pk("høje-taastrup kommune", "Høje-Taastrup Kommune"),
        _pk("lyngby-taarbæk kommune", "Lyngby-Taarbæk Kommune"),
    ]
    assert extract_kommuner(doc, "", pk) == ["Bornholm", "København", "Høje-Taastrup", "Lyngby-Taarbæk"]


def test_kommuner_titel_og_indledning_dedup():
    doc = mkdoc("Sagen vedrører et anlæg i Horsens kommune og i Hernings Kommune.", "Se også Vejle Kommune.")
    assert extract_kommuner(doc, "Påbud i Horsens Kommune", []) == ["Horsens", "Herning"]


def test_ukendt_kommune_udelades_og_ikke_kommune_paaklaget():
    doc = mkdoc("Anlægget ligger i Atlantis Kommune.")
    assert extract_kommuner(doc, "Sag i Atlantis Kommune", [_pk("miljøstyrelsen", "Miljøstyrelsen", "styrelse")]) == []


def test_flere_kommuner_i_titel():
    doc = mkdoc("Intro.")
    assert extract_kommuner(doc, "Sag i Roskilde og Lejre Kommuner", []) == ["Roskilde", "Lejre"]
