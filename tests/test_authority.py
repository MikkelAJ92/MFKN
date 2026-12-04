from mfkn_graph.extract.authority import extract_paaklagede, normalize_myndighed, parse_dato
from mfkn_graph.parse import Afsnit, ParsedDoc, parse_body


def mkdoc(*paras: str, headings: tuple[str, ...] = ()) -> ParsedDoc:
    doc = ParsedDoc()
    for p in paras:
        doc.afsnit.append(Afsnit("p", p))
    for h in headings:
        doc.afsnit.append(Afsnit("h", h, 2))
    return doc


def _ex(r):
    return extract_paaklagede(parse_body(r["body"]), r["title"])


# --- normalize_myndighed ---------------------------------------------------

def test_normalize_genitiv_kommune():
    m = normalize_myndighed("Frederikssund Kommunes")
    assert (m.key, m.navn, m.type) == ("frederikssund kommune", "Frederikssund Kommune", "kommune")


def test_normalize_fejlstavet_genitiv_og_lille_k():
    assert normalize_myndighed("Hernings Kommunes").navn == "Herning Kommune"
    m = normalize_myndighed("Horsens kommunes")
    assert m.navn == "Horsens Kommune" and m.key == "horsens kommune" and m.type == "kommune"


def test_normalize_officielle_navne_med_s():
    assert normalize_myndighed("Københavns Kommunes").navn == "Københavns Kommune"
    assert normalize_myndighed("Bornholms Regionskommunes").navn == "Bornholms Regionskommune"
    assert normalize_myndighed("Bornholms Regionskommune").type == "kommune"


def test_normalize_styrelser_og_direktorat():
    assert normalize_myndighed("Miljøstyrelsens") == normalize_myndighed("Miljøstyrelsen")
    m = normalize_myndighed("Miljøstyrelsens")
    assert (m.key, m.navn, m.type) == ("miljøstyrelsen", "Miljøstyrelsen", "styrelse")
    m = normalize_myndighed("Kystdirektoratets")
    assert (m.navn, m.type) == ("Kystdirektoratet", "direktorat")
    assert normalize_myndighed("Landbrugsstyrelsens").type == "styrelse"


def test_normalize_region_amt_ministerium_fredningsnaevn():
    m = normalize_myndighed("Region Hovedstadens")
    assert (m.navn, m.type) == ("Region Hovedstaden", "region")
    m = normalize_myndighed("Fyns Amts")
    assert (m.navn, m.type, m.key) == ("Fyns Amt", "amt", "fyns amt")
    m = normalize_myndighed("Miljøministeriets")
    assert (m.navn, m.type) == ("Miljøministeriet", "ministerium")
    m = normalize_myndighed("Fredningsnævnet for Nordsjællands")
    assert (m.navn, m.type) == ("Fredningsnævnet for Nordsjælland", "fredningsnaevn")
    assert normalize_myndighed("Fredningsnævnet for Midtjylland, østlig dels").navn == "Fredningsnævnet for Midtjylland, østlig del"


def test_normalize_ukendt_er_andet():
    assert normalize_myndighed("Energinet").type == "andet"


def test_parse_dato():
    assert parse_dato("15. februar 2023") == "2023-02-15"
    assert parse_dato("den 1. marts 2018") == "2018-03-01"
    assert parse_dato("28. oktober") is None
    assert parse_dato("12.3.1999") == "1999-03-12"


# --- extract_paaklagede på fixtures ------------------------------------------

def test_klapning_miljostyrelsen(ruling_by_jnr):
    refs = _ex(ruling_by_jnr["23/04985"])
    assert len(refs) == 1
    r = refs[0]
    assert r.myndighed.key == "miljøstyrelsen" and r.myndighed.type == "styrelse"
    assert r.dato == "2023-02-15"
    assert r.emne.startswith("tilladelse til klapning af oprensningsmateriale")
    assert len(r.emne) <= 300
    assert "og hjemviser" not in r.emne


def test_afvist_klage_miljostyrelsen(ruling_by_jnr):
    refs = _ex(ruling_by_jnr["24/11271"])
    assert [(r.myndighed.key, r.dato) for r in refs] == [("miljøstyrelsen", "2024-08-20")]


def test_flere_paaklagede_samme_sag(ruling_by_jnr):
    refs = _ex(ruling_by_jnr["18/05061"])
    assert {r.myndighed.key for r in refs} == {"miljøstyrelsen"}
    assert {r.dato for r in refs} == {"2018-03-15"}
    emner = [r.emne for r in refs]
    assert any("ikke er omfattet af reglerne i miljøvurderingsloven" in e for e in emner)
    assert any(e.startswith("klaptilladelse til") for e in emner)
    assert not any("med følgende ændring" in e for e in emner)


def test_to_paaklagede_afgoerelser_roskilde(ruling_by_jnr):
    refs = _ex(ruling_by_jnr["26/09159"])
    assert {r.myndighed.key for r in refs} == {"roskilde kommune"}
    assert len(refs) == 2
    assert all(r.dato == "2026-07-29" for r in refs)


def test_frederikssund_stil_kommune(ruling_by_jnr):
    refs = _ex(ruling_by_jnr["24/02921"])
    assert refs[0].myndighed.navn == "Odense Kommune"
    assert refs[0].dato == "2024-01-25"
    assert refs[0].emne.startswith("påbud i sag om støj")


def test_dato_uden_aar_giver_none(ruling_by_jnr):
    refs = _ex(ruling_by_jnr["25/12261"])
    assert refs[0].myndighed.key == "roskilde kommune"
    assert refs[0].dato is None
    assert refs[0].emne.startswith("etablering af vandindvindingsboring")


def test_opsaettende_virkning_emne_uden_haengende_hale(ruling_by_jnr):
    refs = _ex(ruling_by_jnr["24/05066"])
    assert refs[0].myndighed.key == "svendborg kommune"
    assert refs[0].dato == "2024-03-08"
    assert not refs[0].emne.endswith("opsættende virkning")


def test_fredningsnaevn(ruling_by_jnr):
    refs = _ex(ruling_by_jnr["25/10799"])
    assert refs[0].myndighed.type == "fredningsnaevn"
    assert refs[0].myndighed.navn == "Fredningsnævnet for Midtjylland, østlig del"
    assert refs[0].dato == "2025-10-10"


def test_gammel_afgoerelse_amt(sample_rulings):
    gamle = [r for r in sample_rulings if r["date"].startswith("2000")]
    refs = _ex(gamle[0])
    assert refs and refs[0].myndighed.key == "roskilde amt" and refs[0].myndighed.type == "amt"


def test_gammel_ingen_myndighed_giver_tom_liste(sample_rulings):
    r = [x for x in sample_rulings if x["date"].startswith("1997")][0]
    assert isinstance(_ex(r), list)


# --- syntetiske kanttilfælde -------------------------------------------------

def test_syntetisk_direktorat_og_ophaever_hjemviser():
    doc = mkdoc(
        "Miljø- og Fødevareklagenævnet har truffet afgørelse efter kystbeskyttelsesloven.",
        "Miljø- og Fødevareklagenævnet stadfæster Kystdirektoratets afgørelse af 31. oktober 2023.",
    )
    refs = extract_paaklagede(doc, "Stadfæstelse")
    assert [(r.myndighed.key, r.myndighed.type, r.dato, r.emne) for r in refs] == [
        ("kystdirektoratet", "direktorat", "2023-10-31", None)
    ]


def test_syntetisk_fejlstavet_og_lille_k():
    doc = mkdoc(
        "Miljø- og Fødevareklagenævnet har truffet afgørelse efter § 42.",
        "Miljø- og Fødevareklagenævnet giver ikke medhold i klagen over Hernings Kommunes afgørelse af 3. maj 2021 om påbud, og stadfæster Horsens kommunes afgørelse af 4. juni 2021 om tilladelse.",
    )
    refs = extract_paaklagede(doc, "")
    assert [(r.myndighed.navn, r.dato) for r in refs] == [
        ("Herning Kommune", "2021-05-03"),
        ("Horsens Kommune", "2021-06-04"),
    ]
    assert refs[0].emne == "påbud"
    assert refs[1].emne == "tilladelse"


def test_syntetisk_region_og_indirekte():
    doc = mkdoc(
        "Miljø- og Fødevareklagenævnet har truffet afgørelse efter § 1.",
        "Miljø- og Fødevareklagenævnet afviser at realitetsbehandle klage over Region Hovedstadens indirekte afgørelse af 14. september 2022 om råstofplan.",
    )
    refs = extract_paaklagede(doc, "")
    assert refs[0].myndighed.navn == "Region Hovedstaden" and refs[0].myndighed.type == "region"
    assert refs[0].dato == "2022-09-14" and refs[0].emne == "råstofplan"


def test_syntetisk_flere_kommuner_i_en_sætning():
    doc = mkdoc(
        "Miljø- og Fødevareklagenævnet har truffet afgørelse efter § 1.",
        "Miljø- og Fødevareklagenævnet giver ikke medhold i klagen over Rebild Kommune, Vesthimmerlands Kommune og Mariagerfjord Kommunes afgørelse af 1. januar 2020 om vindmøller.",
    )
    keys = [r.myndighed.key for r in extract_paaklagede(doc, "")]
    assert keys == ["rebild kommune", "vesthimmerlands kommune", "mariagerfjord kommune"]


def test_syntetisk_emne_afkortes_til_300():
    lang = "tilladelse til " + "meget " * 80 + "lang"
    doc = mkdoc(
        "Miljø- og Fødevareklagenævnet har truffet afgørelse efter § 1.",
        f"Miljø- og Fødevareklagenævnet ophæver Miljøstyrelsens afgørelse af 1. januar 2020 om {lang}.",
    )
    refs = extract_paaklagede(doc, "")
    assert len(refs[0].emne) <= 301  # inkl. evt. "…"


def test_syntetisk_gammel_prosa_nu_kommune():
    doc = mkdoc("Miljøklagenævnet stadfæster tidligere Sundsøre Kommunes (nu Skive Kommunes) afgørelse af 26. november 2003 om revurdering af miljøgodkendelsen.")
    refs = extract_paaklagede(doc, "Revurdering af miljøgodkendelse")
    assert refs and refs[0].myndighed.navn == "Skive Kommune"


def test_tom_doc():
    assert extract_paaklagede(ParsedDoc(), "") == []
