import pytest

from mfkn_graph.extract import vocab
from mfkn_graph.extract.outcome import extract_afgjort_af, extract_klagegebyr, extract_udfald
from mfkn_graph.parse import Afsnit, ParsedDoc, parse_body

INTRO = "Miljø- og Fødevareklagenævnet har truffet afgørelse efter miljøbeskyttelseslovens § 42."


def mkdoc(*paras: str) -> ParsedDoc:
    doc = ParsedDoc()
    for p in paras:
        doc.afsnit.append(Afsnit("p", p))
    return doc


def navne(doc, titel):
    return [u.navn for u in extract_udfald(doc, titel)]


def parsed(r):
    return parse_body(r["body"])


# --- vokabular -------------------------------------------------------------

def test_vokabular_medhold_for_klager():
    m = vocab.MEDHOLD_FOR_KLAGER
    k = vocab.UDFALD_KATEGORI
    assert m["Ophævelse"] is True and m["Ophævelse og hjemvisning"] is True and m["Hjemvisning"] is True
    assert m["Ændring"] is True and m["Stadfæstelse med ændring"] is True and m["Ugyldighed"] is True
    assert m["Medhold"] is True and m["Delvist medhold"] is True
    assert m["Stadfæstelse"] is False and m["Ikke medhold"] is False
    # Formalitet og processuelle delafgørelser indgår ikke i realitets-medholdsandelen
    assert m["Afvisning"] is None and m["Andet"] is None
    assert m["Afslag på opsættende virkning"] is None and m["Opsættende virkning tillagt"] is None
    assert m["Afslag på genoptagelse"] is None and m["Genoptagelse"] is None
    assert k["Ophævelse"] == "realitet" and k["Afvisning"] == "formalitet"
    assert k["Afslag på opsættende virkning"] == "processuel" and k["Andet"] == "andet"
    # alle udfald fra DESIGN.md §4.3
    for n in [
        "Stadfæstelse", "Stadfæstelse med ændring", "Ændring", "Ophævelse", "Ophævelse og hjemvisning", "Hjemvisning",
        "Medhold", "Ikke medhold", "Delvist medhold", "Afvisning", "Afslag på opsættende virkning",
        "Opsættende virkning tillagt", "Afslag på genoptagelse", "Genoptagelse", "Nægtelse", "Ugyldighed",
        "Sagen henlagt/bortfaldet", "Andet",
    ]:
        assert n in vocab.UDFALD_BY_NAVN


def test_normalize_udsteder():
    assert vocab.normalize_udsteder("Miljø og Fødevareklagenævnet") == "MFKN"
    assert vocab.normalize_udsteder("Miljø- og Fødevareklagenævnet") == "MFKN"
    assert vocab.normalize_udsteder("Natur- og Miljøklagenævnet") == "NMKN"
    assert vocab.normalize_udsteder("Naturklagenævnet") == "NKN"
    assert vocab.normalize_udsteder("Miljøklagenævnet") == "MKN"
    assert vocab.normalize_udsteder("MFKN") == "MFKN"
    assert vocab.normalize_udsteder(None) is None


def test_98_kommuner():
    assert len(vocab.KOMMUNER) == 98 == len(set(vocab.KOMMUNER))


# --- udfald fra fixtures -----------------------------------------------------

@pytest.mark.parametrize(
    "jnr,forventet",
    [
        ("23/04985", ["Ophævelse og hjemvisning"]),
        ("24/11271", ["Afvisning"]),
        ("18/05061", ["Ikke medhold", "Stadfæstelse med ændring"]),
        ("26/05746", ["Afslag på opsættende virkning"]),
        ("26/09159", ["Ikke medhold", "Afvisning"]),
        ("24/02921", ["Stadfæstelse"]),
        ("25/12261", ["Ikke medhold"]),
        ("26/08581", ["Afslag på opsættende virkning"]),
        ("24/05066", ["Afslag på opsættende virkning"]),
        ("25/10799", ["Ikke medhold"]),
    ],
)
def test_udfald_fixtures(ruling_by_jnr, jnr, forventet):
    r = ruling_by_jnr[jnr]
    assert navne(parsed(r), r["title"]) == forventet


def test_udfald_raw_er_matchet_tekst(ruling_by_jnr):
    r = ruling_by_jnr["23/04985"]
    (u,) = extract_udfald(parsed(r), r["title"])
    assert u.raw.lower().startswith("ophævelse og hjemvisning")


def test_udfald_gammel_orienterer(sample_rulings):
    r = [x for x in sample_rulings if x["date"].startswith("2005")][0]
    assert navne(parsed(r), r["title"]) == ["Ændring"]  # "Naturklagenævnet ændrede herefter amtets afgørelse"


def test_udfald_gammel_aldrig_andet(sample_rulings):
    # ældre resuméer uden skabelon: aldrig "Andet" (kun hvad mønstrene giver, evt. tom liste)
    for aar in ("1997", "2000"):
        r = [x for x in sample_rulings if x["date"].startswith(aar)][0]
        assert "Andet" not in navne(parsed(r), r["title"])


# --- udfald syntetisk --------------------------------------------------------

@pytest.mark.parametrize(
    "titel,forventet",
    [
        ("Ophævelse og hjemvisning i sag om tilladelse", ["Ophævelse og hjemvisning"]),
        ("Ophævelse af afgørelse om påbud", ["Ophævelse"]),
        ("Hjemvisning af sag om dispensation", ["Hjemvisning"]),
        ("Stadfæstelse med ændring af tilladelse til drift", ["Stadfæstelse med ændring"]),
        ("Stadfæstelse af afgørelse om ændring af vilkår", ["Stadfæstelse"]),
        ("Ikke medhold i klage over påbud", ["Ikke medhold"]),
        ("Medhold i klage over påbud", ["Medhold"]),
        ("Delvist medhold i klage over påbud", ["Delvist medhold"]),
        ("Afvisning af klage over tilladelse", ["Afvisning"]),
        ("AFVISNING AF KLAGE", ["Afvisning"]),
        ("Afslag på opsættende virkning af klage", ["Afslag på opsættende virkning"]),
        ("Afslag på ophævelse af opsættende virkning vedrørende klager", ["Afslag på opsættende virkning"]),
        ("Afslag på anmodning om genoptagelse af sag", ["Afslag på genoptagelse"]),
        ("Genoptagelse af sag om miljøgodkendelse", ["Genoptagelse"]),
        ("Opsættende virkning i sag om vindmøller", ["Opsættende virkning tillagt"]),
        ("Ikke medhold i klage over indirekte afgørelse og stadfæstelse af klaptilladelse", ["Ikke medhold", "Stadfæstelse"]),
        ("Ikke medhold i klage over afgørelse\n\nAfvisning af klage over tilladelse", ["Ikke medhold", "Afvisning"]),
    ],
)
def test_udfald_titel(titel, forventet):
    assert navne(mkdoc(INTRO), titel) == forventet


def test_udfald_ikke_medhold_giver_ikke_ogsaa_medhold():
    assert navne(mkdoc(INTRO), "Ikke medhold i klage") == ["Ikke medhold"]


def test_udfald_ændring_i_emne_er_ikke_udfald():
    # "ændring" midt i titlen må ikke give udfaldet Ændring
    assert navne(mkdoc(INTRO), "Afslag på ansøgning om ændring af tilladelse") != ["Ændring"]


def test_udfald_fra_verber_naar_titel_mangler():
    doc = mkdoc(
        INTRO,
        "Miljø- og Fødevareklagenævnet ophæver Odense Kommunes afgørelse af 1. januar 2020 om påbud, og hjemviser sagen til fornyet behandling.",
    )
    us = extract_udfald(doc, "Afgørelse i sag om påbud")
    assert [u.navn for u in us] == ["Ophævelse og hjemvisning"]
    assert us[0].raw.startswith("ophæver")


@pytest.mark.parametrize(
    "saetning,forventet",
    [
        ("Miljø- og Fødevareklagenævnet stadfæster Odense Kommunes afgørelse af 1. januar 2020 om påbud.", "Stadfæstelse"),
        ("Miljø- og Fødevareklagenævnet stadfæster Odense Kommunes afgørelse af 1. januar 2020 om påbud med følgende ændring af vilkår 3:", "Stadfæstelse med ændring"),
        ("Miljø- og Fødevareklagenævnet giver ikke medhold i klagen over Odense Kommunes afgørelse.", "Ikke medhold"),
        ("Natur- og Miljøklagenævnet kan ikke give medhold i klagen over Odense Kommunes afgørelse.", "Ikke medhold"),
        ("Miljø- og Fødevareklagenævnet giver medhold i klagen over Odense Kommunes afgørelse.", "Medhold"),
        ("Miljø- og Fødevareklagenævnet afviser at realitetsbehandle klage over Faxe Kommunes indirekte afgørelse af 14. september 2026 om påbud.", "Afvisning"),
        ("Miljø- og Fødevareklagenævnet meddeler afslag på anmodningen om at tillægge klagen opsættende virkning.", "Afslag på opsættende virkning"),
        ("Miljø- og Fødevareklagenævnet hjemviser sagen til fornyet behandling.", "Hjemvisning"),
    ],
)
def test_udfald_verber(saetning, forventet):
    assert navne(mkdoc(INTRO, saetning), "Afgørelse i sag om noget") == [forventet]


def test_udfald_passiv_i_aeldre_afgoerelse():
    doc = mkdoc("Sagen vedrører en klage.", "Miljøklagenævnet har truffet afgørelse.", "Klagen afvises.")
    assert navne(doc, "Svineproduktion, godkendelse.") == ["Afvisning"]
    doc = mkdoc("Sagen vedrører en klage.", "Afgørelsen stadfæstes.")
    assert navne(doc, "Svineproduktion, godkendelse.") == ["Stadfæstelse"]


def test_udfald_ikke_betinget_passiv():
    doc = mkdoc("Klager anfører, at miljøgodkendelsen bør ophæves.", "Sagen drøftes.")
    assert navne(doc, "Svineproduktion, godkendelse.") == []


def test_udfald_andet_kun_med_moderne_indledning():
    doc = mkdoc(INTRO, "Miljø- og Fødevareklagenævnet træffer en særlig beslutning.")
    assert navne(doc, "Særlig sag") == ["Andet"]
    assert extract_udfald(mkdoc("Intet at se her."), "Særlig sag") == []


def test_udfald_ophaevelse_plus_hjemvisning_slaas_sammen():
    doc = mkdoc("Sagen.", "Afgørelsen ophæves.", "Sagen hjemvises til fornyet behandling.")
    assert navne(doc, "Svineproduktion.") == ["Ophævelse og hjemvisning"]


# --- klagegebyr ---------------------------------------------------------------

def test_klagegebyr_fixtures(ruling_by_jnr):
    assert extract_klagegebyr(parsed(ruling_by_jnr["23/04985"])) is True
    assert extract_klagegebyr(parsed(ruling_by_jnr["24/11271"])) is True
    assert extract_klagegebyr(parsed(ruling_by_jnr["18/05061"])) is False
    assert extract_klagegebyr(parsed(ruling_by_jnr["24/02921"])) is False
    assert extract_klagegebyr(parsed(ruling_by_jnr["26/05746"])) is None  # opsættende virkning: ingen gebyr-sætning


@pytest.mark.parametrize(
    "tekst,forventet",
    [
        ("Det indbetalte klagegebyr tilbagebetales.", True),
        ("Det indbetalte klagegebyr tilbagebetales ikke.", False),
        ("De indbetalte klagegebyrer tilbagebetales.", True),
        ("De indbetalte klagegebyrer tilbagebetales ikke.", False),
        ("Klagegebyret tilbagebetales delvist.", None),
        ("Gebyrbekendtgørelsens § 2, stk. 6.", None),
        ("Intet om gebyr.", None),
    ],
)
def test_klagegebyr_syntetisk(tekst, forventet):
    assert extract_klagegebyr(mkdoc(INTRO, tekst)) is forventet


# --- afgjort af ----------------------------------------------------------------

def test_afgjort_af_fixtures(ruling_by_jnr, sample_rulings):
    assert extract_afgjort_af(parsed(ruling_by_jnr["23/04985"])) == "formanden"
    assert extract_afgjort_af(parsed(ruling_by_jnr["25/12261"])) == "formanden"
    gammel = [x for x in sample_rulings if x["date"].startswith("2000")][0]
    assert extract_afgjort_af(parsed(gammel)) == "formanden"  # "(formanden på nævnets vegne) traf …"
    gammel97 = [x for x in sample_rulings if x["date"].startswith("1997")][0]
    assert extract_afgjort_af(parsed(gammel97)) is None


@pytest.mark.parametrize(
    "tekst,forventet",
    [
        ("Afgørelsen er truffet af formanden på nævnets vegne, jf. § 8 i lov om Miljø- og Fødevareklagenævnet.", "formanden"),
        ("Afgørelsen er truffet af nævnets formand, X, og 4 medlemmer.", "naevnet"),
        ("Afgørelsen er truffet af nævnets næstformand og følgende medlemmer af nævnet.", "naevnet"),
        ("Afgørelsen er truffet af nævnet.", "naevnet"),
        ("Nævnet har truffet afgørelse i møde den 3. maj 2021.", "naevnet"),
        ("Intet her.", None),
    ],
)
def test_afgjort_af_syntetisk(tekst, forventet):
    assert extract_afgjort_af(mkdoc(INTRO, tekst)) == forventet
