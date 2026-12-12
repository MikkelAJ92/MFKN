import pytest

from mfkn_graph.extract import vocab
from mfkn_graph.extract.topics import extract_emner
from mfkn_graph.parse import Afsnit, ParsedDoc, parse_body

INTRO = "Miljø- og Fødevareklagenævnet har truffet afgørelse efter miljøbeskyttelseslovens § 42."


def mkdoc(*paras: str, headings: tuple[str, ...] = ()) -> ParsedDoc:
    doc = ParsedDoc()
    for p in paras:
        doc.afsnit.append(Afsnit("p", p))
    for h in headings:
        doc.afsnit.append(Afsnit("h", h, 2))
    return doc


def emner(r):
    return extract_emner(parse_body(r["body"]), r["title"])


def by_name(refs):
    return {e.navn: e.kilde for e in refs}


def test_taksonomi_navne_unikke_og_regex_gyldige():
    navne = [e.navn for e in vocab.EMNER]
    assert len(navne) == len(set(navne))
    vocab.compile_emner()  # kaster ved ugyldig regex
    for n in [
        "tilladelse", "miljøgodkendelse", "påbud", "forbud", "afslag", "dispensation", "§ 25-tilladelse",
        "ikke-omfattet-afgørelse", "indirekte afgørelse", "tilsyn/håndhævelse", "lovliggørelse", "aktindsigt",
        "klapning/havbundsmateriale", "vindmøller", "solcelleanlæg", "husdyrbrug/biogas", "spildevand/udledning",
        "regnvandsbassin", "jordforurening", "affald", "støj", "lugt", "grundvand/BNBO/pesticider", "boring/brønd",
        "råstofindvinding", "vejanlæg", "havn/kyst", "lokalplan/kommuneplan", "industri/virksomhed (listevirksomhed)",
        "skydebane/motorsport", "tankanlæg/olie", "slam", "kemikalier",
    ]:
        assert n in vocab.EMNER_BY_NAVN, n


def test_klapning_titel(ruling_by_jnr):
    r = ruling_by_jnr["23/04985"]
    e = by_name(emner(r))
    assert e["klapning/havbundsmateriale"] == "titel"
    assert e["tilladelse"] == "titel"
    assert 1 <= len(e) <= 4


def test_stoej_paabud_titel(ruling_by_jnr):
    e = by_name(emner(ruling_by_jnr["24/02921"]))
    assert e["påbud"] == "titel" and e["støj"] == "titel"


def test_screening_og_vindmoeller(ruling_by_jnr):
    e = by_name(emner(ruling_by_jnr["24/05066"]))
    assert e["§ 25-tilladelse"] == "titel" and e["vindmøller"] == "titel"
    assert "afslag" not in e  # "Afslag på opsættende virkning" er udfald, ikke emne
    e = by_name(emner(ruling_by_jnr["25/12261"]))
    assert e["screeningsafgørelse (ikke miljøvurderingspligt)"] == "titel"
    assert e["grundvand/BNBO/pesticider"] == "titel"  # vandindvinding


def test_fredning_titel(ruling_by_jnr):
    e = by_name(emner(ruling_by_jnr["25/10799"]))
    assert e["fredning"] == "titel"


def test_indirekte_afgoerelse(ruling_by_jnr):
    e = by_name(emner(ruling_by_jnr["18/05061"]))
    assert e["klapning/havbundsmateriale"] == "titel"
    assert e["ikke-omfattet-afgørelse"] == "titel"


def test_udfaldspraefiks_giver_ikke_emne():
    doc = mkdoc(INTRO)
    assert extract_emner(doc, "Afslag på anmodning om genoptagelse af sag om støj fra virksomhed").__len__() >= 1
    e = by_name(extract_emner(doc, "Afslag på anmodning om genoptagelse af sag om støj fra virksomhed"))
    assert "afslag" not in e and e["støj"] == "titel"


def test_kilde_tekst_kommer_fra_indledning_og_overskrifter():
    doc = mkdoc(
        INTRO,
        "Miljø- og Fødevareklagenævnet stadfæster Odense Kommunes afgørelse af 1. januar 2020 om lugtgener fra svinestald.",
        "Her står meget om støj og vindmøller i brødteksten.",  # efter indledning/overskrift? indledning = alt før første h
        headings=("2. Sagens oplysninger",),
    )
    e = by_name(extract_emner(doc, "Stadfæstelse af afgørelse i sag"))
    assert e.get("lugt") == "tekst" and e.get("husdyrbrug/biogas") == "tekst"


def test_brodtekst_efter_foerste_overskrift_ignoreres():
    doc = ParsedDoc()
    doc.afsnit = [
        Afsnit("p", INTRO),
        Afsnit("p", "Miljø- og Fødevareklagenævnet stadfæster Odense Kommunes afgørelse af 1. januar 2020 om påbud."),
        Afsnit("h", "1. Klagen", 2),
        Afsnit("p", "Der klages over støj, lugt, vindmøller, solceller og spildevand fra en skydebane."),
    ]
    e = by_name(extract_emner(doc, "Stadfæstelse af afgørelse"))
    assert set(e) == {"påbud"}


def test_titel_vinder_over_tekst():
    doc = mkdoc(INTRO, "Miljø- og Fødevareklagenævnet stadfæster Odense Kommunes afgørelse af 1. januar 2020 om støj og lugt.")
    e = by_name(extract_emner(doc, "Stadfæstelse af afgørelse om støj fra virksomhed"))
    assert e["støj"] == "titel" and e["lugt"] == "tekst"


def test_max_fire_emner():
    doc = mkdoc(INTRO)
    refs = extract_emner(doc, "Påbud om støj, lugt, spildevand, affald og solceller fra husdyrbrug")
    assert len(refs) == 4
    assert all(e.kilde == "titel" for e in refs)


@pytest.mark.parametrize(
    "titel,forventet",
    [
        ("Ophævelse og hjemvisning i sag om miljøgodkendelse til svineproduktion", {"miljøgodkendelse", "husdyrbrug/biogas"}),
        ("Afvisning af klage over tilladelse til udledning af regnvand fra regnvandsbassin", {"tilladelse", "spildevand/udledning", "regnvandsbassin"}),
        ("Stadfæstelse af påbud om oprydning af jordforurening", {"påbud", "jordforurening"}),
        ("Ikke medhold i klage over dispensation til skydebane", {"dispensation", "skydebane/motorsport"}),
        ("Afgørelse i sag om solcelleanlæg ved Roskilde", {"solcelleanlæg"}),
        ("Tilsyn med havn og sejlrende", {"tilsyn/håndhævelse", "havn/kyst"}),
        ("Boring til jordvarme", {"boring/brønd"}),
        ("Tankanlæg til olie", {"tankanlæg/olie"}),
    ],
)
def test_syntetiske_titler(titel, forventet):
    assert forventet <= set(by_name(extract_emner(mkdoc(INTRO), titel)))


def test_koebenhavn_er_ikke_havn():
    e = by_name(extract_emner(mkdoc(INTRO), "Stadfæstelse af påbud i Københavns Kommune"))
    assert "havn/kyst" not in e


def test_gammel_orienterer_titel_ignoreres(sample_rulings):
    r = [x for x in sample_rulings if x["date"].startswith("2005")][0]
    refs = extract_emner(parse_body(r["body"]), r["title"])
    assert all(e.kilde == "tekst" for e in refs)
    assert 1 <= len(refs) <= 4
    assert "husdyrbrug/biogas" in by_name(refs)


def test_tom_doc_og_titel():
    assert extract_emner(ParsedDoc(), "") == []


@pytest.mark.parametrize("titel,forventet", [
    ("Stadfæstelse af afgørelse om § 8-tilladelse til boliger på kortlagt grund", "§ 8-tilladelse"),
    ("Ikke medhold i klage over tilladelse efter jordforureningslovens § 8 til byggeri", "§ 8-tilladelse"),
    ("Ophævelse af afgørelse om kortlægning på vidensniveau 2", "kortlægning (V1/V2)"),
    ("Stadfæstelse af V2-kortlægning af ejendom i Vejle", "kortlægning (V1/V2)"),
    ("Hjemvisning af vandindvindingstilladelse til markvanding", "vandindvindingstilladelse"),
    ("Ikke medhold i klage over tilladelse til indvinding af grundvand", "vandindvindingstilladelse"),
    ("Stadfæstelse af afgørelse om, at arealet er omfattet af naturbeskyttelseslovens § 3", "§ 3-beskyttelse (registrering/tilstandsændring)"),
    ("Afslag på dispensation til tilstandsændring af mose", "§ 3-beskyttelse (registrering/tilstandsændring)"),
    ("Afvisning af klage over vandområdeplan og indsatsprogram", "vandområdeplan/miljømål"),
])
def test_boelge1_emner(titel, forventet):
    assert forventet in by_name(extract_emner(mkdoc(INTRO), titel))


@pytest.mark.parametrize("titel,ikke", [
    ("Påbud efter miljøbeskyttelseslovens § 33 om støj", "§ 3-beskyttelse (registrering/tilstandsændring)"),
    ("Stadfæstelse af § 25-tilladelse til biogasanlæg", "§ 8-tilladelse"),
    ("Påbud om undersøgelse af forurening på 18 matrikler", "§ 8-tilladelse"),
])
def test_boelge1_emner_ikke_falske(titel, ikke):
    assert ikke not in by_name(extract_emner(mkdoc(INTRO), titel))
