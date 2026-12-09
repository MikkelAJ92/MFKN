"""Vokabular og normalisering for retsakter (DESIGN §4.5).

Alt her er data + små rene funktioner; ingen afhængighed af parse/models.

- ``RETSAKTER``: key -> (pænt navn, RetsaktType) for kendte retsakter.
- ``ALIAS``: afvigende ordformer -> key.
- ``EU_NUMRE``: direktiv-/forordningsnummer ("92/43") -> key.
- ``LOV_TITLER`` / ``BEK_TITLER``: titel-fragmenter efter "om" -> key (bruges både til
  "lov om X" i brødtekst og til fodnote-titler).
- ``normalize_ord`` / ``eu_key`` / ``titel_til_key``: opslagsfunktioner.
- ``parse_dato``: danske datoer -> ISO.
"""
from __future__ import annotations

import re

# ---------------------------------------------------------------------------
# Datoer
# ---------------------------------------------------------------------------

MAANEDER = {
    "januar": 1, "februar": 2, "marts": 3, "april": 4, "maj": 5, "juni": 6,
    "juli": 7, "august": 8, "september": 9, "oktober": 10, "november": 11, "december": 12,
}
MAANED_RE = "(?:" + "|".join(MAANEDER) + ")"


def parse_dato(dag: str | int, maaned: str, aar: str | int) -> str | None:
    """('19', 'februar', '2024') -> '2024-02-19'; None hvis ugyldig."""
    m = MAANEDER.get(str(maaned).strip().lower().rstrip("."))
    if not m:
        return None
    try:
        d, y = int(dag), int(aar)
    except (TypeError, ValueError):
        return None
    if not (1 <= d <= 31 and 1800 <= y <= 2100):
        return None
    return f"{y:04d}-{m:02d}-{d:02d}"


# ---------------------------------------------------------------------------
# Kendte retsakter
# ---------------------------------------------------------------------------

_L, _B, _D, _K, _A = "lov", "bekendtgoerelse", "direktiv", "konvention", "andet"

RETSAKTER: dict[str, tuple[str, str]] = {
    # love
    "miljøbeskyttelsesloven": ("Miljøbeskyttelsesloven", _L),
    "miljøvurderingsloven": ("Miljøvurderingsloven", _L),
    "havmiljøloven": ("Havmiljøloven", _L),
    "planloven": ("Planloven", _L),
    "naturbeskyttelsesloven": ("Naturbeskyttelsesloven", _L),
    "husdyrbrugloven": ("Husdyrbrugloven", _L),
    "vandforsyningsloven": ("Vandforsyningsloven", _L),
    "jordforureningsloven": ("Jordforureningsloven", _L),
    "råstofloven": ("Råstofloven", _L),
    "kystbeskyttelsesloven": ("Kystbeskyttelsesloven", _L),
    "vandløbsloven": ("Vandløbsloven", _L),
    "miljømålsloven": ("Miljømålsloven", _L),
    "vandplanlægningsloven": ("Vandplanlægningsloven", _L),
    "forvaltningsloven": ("Forvaltningsloven", _L),
    "offentlighedsloven": ("Offentlighedsloven", _L),
    "miljøoplysningsloven": ("Miljøoplysningsloven", _L),
    "mfkn-loven": ("Lov om Miljø- og Fødevareklagenævnet", _L),
    "nmkn-loven": ("Lov om Natur- og Miljøklagenævnet", _L),
    "kommunestyrelsesloven": ("Kommunestyrelsesloven", _L),
    # bekendtgørelser
    "gebyrbekendtgørelsen": ("Gebyrbekendtgørelsen", _B),
    "habitatbekendtgørelsen": ("Habitatbekendtgørelsen", _B),
    "vvm-bekendtgørelsen": ("VVM-bekendtgørelsen", _B),
    "miljøgodkendelsesbekendtgørelsen": ("Miljøgodkendelsesbekendtgørelsen", _B),
    "husdyrgødningsbekendtgørelsen": ("Husdyrgødningsbekendtgørelsen", _B),
    "klapbekendtgørelsen": ("Klapbekendtgørelsen", _B),
    "støjbekendtgørelsen": ("Støjbekendtgørelsen", _B),
    "spildevandsbekendtgørelsen": ("Spildevandsbekendtgørelsen", _B),
    "indsatsbekendtgørelsen": ("Indsatsbekendtgørelsen", _B),
    "miljømålsbekendtgørelsen": ("Miljømålsbekendtgørelsen", _B),
    "udledningsbekendtgørelsen": ("Udledningsbekendtgørelsen", _B),
    "affaldsbekendtgørelsen": ("Affaldsbekendtgørelsen", _B),
    "bnbo-bekendtgørelsen": ("BNBO-bekendtgørelsen", _B),
    # vejledninger
    "støjvejledningen": ("Støjvejledningen", _A),
    # EU
    "vvm-direktivet": ("VVM-direktivet", _D),
    "smv-direktivet": ("SMV-direktivet", _D),
    "habitatdirektivet": ("Habitatdirektivet", _D),
    "fuglebeskyttelsesdirektivet": ("Fuglebeskyttelsesdirektivet", _D),
    "vandrammedirektivet": ("Vandrammedirektivet", _D),
    "havstrategidirektivet": ("Havstrategidirektivet", _D),
    "ie-direktivet": ("IE-direktivet", _D),
    "grundvandsdirektivet": ("Grundvandsdirektivet", _D),
    "miljøoplysningsdirektivet": ("Miljøoplysningsdirektivet", _D),
    "affaldsdirektivet": ("Affaldsdirektivet", _D),
    "miljøkvalitetsdirektivet": ("Miljøkvalitetsdirektivet", _D),
    "byspildevandsdirektivet": ("Byspildevandsdirektivet", _D),
    "miljøansvarsdirektivet": ("Miljøansvarsdirektivet", _D),
    "seveso-direktivet": ("Seveso-direktivet", _D),
    # konventioner
    "århuskonventionen": ("Århuskonventionen", _K),
    "espookonventionen": ("Espookonventionen", _K),
}

#: Afvigende ordformer (efter genitiv-/bestemthedsnormalisering) -> key
ALIAS: dict[str, str] = {
    "vvm-loven": "miljøvurderingsloven",
    "samlebekendtgørelsen": "vvm-bekendtgørelsen",
    "miljøloven": "miljøbeskyttelsesloven",
    "planlægningsloven": "planloven",
    "miljøvurderingloven": "miljøvurderingsloven",
    "aarhuskonventionen": "århuskonventionen",
    "miljøbeskyttelseloven": "miljøbeskyttelsesloven",
    "naturbeskyttelseloven": "naturbeskyttelsesloven",
    "husdyrbrugbekendtgørelsen": "husdyrbrugsbekendtgørelsen",
    "habitatsdirektivet": "habitatdirektivet",
    "habitdirektivet": "habitatdirektivet",
    "fugebeskyttelsesdirektivet": "fuglebeskyttelsesdirektivet",
    "habitbekendtgørelsen": "habitatbekendtgørelsen",
    "landplandirektivet": "landsplandirektivet",
    "landsplansdirektivet": "landsplandirektivet",
    "sevesodirektivet": "seveso-direktivet",
    "listebekendtgørelsen": "listebekendtgørelsen",
    "godkendelsesbekendtgørelsen": "miljøgodkendelsesbekendtgørelsen",
    "vand-rammedirektivet": "vandrammedirektivet",
    "miljøvurderingslovene": "miljøvurderingsloven",
    "vvm-bekendtgørelsen": "vvm-bekendtgørelsen",
    "habitat-bekendtgørelsen": "habitatbekendtgørelsen",
    "klagenævnsloven": "mfkn-loven",
    "nævnsloven": "mfkn-loven",
    "klapbekendtgørelsen": "klapbekendtgørelsen",
    "miljøvurderingsdirektivet": "vvm-direktivet",
    "vvm-direktivet": "vvm-direktivet",
    "smv-direktivet": "smv-direktivet",
    "planmiljødirektivet": "smv-direktivet",
    "habitat-direktivet": "habitatdirektivet",
    "fuglebeskyttelses-direktivet": "fuglebeskyttelsesdirektivet",
    "fugledirektivet": "fuglebeskyttelsesdirektivet",
    "vandrammedirektivet": "vandrammedirektivet",
    "industriemissionsdirektivet": "ie-direktivet",
    "århus-konventionen": "århuskonventionen",
    "støjvejledningen": "støjvejledningen",
    # stavevarianter (bindeled, bindestreg, tastefejl) fundet ved gennemgang af Retsakt-noderne
    "husdyrbrugsloven": "husdyrbrugloven",
    "hysdyrbrugloven": "husdyrbrugloven",
    "cityringloven": "cityringsloven",
    "smvdirektivet": "smv-direktivet",
    "vvmbekendtgørelsen": "vvm-bekendtgørelsen",
    "vvmvejledningen": "vvm-vejledningen",
    "motor-sportsvejledningen": "motorsportsvejledningen",
    "lugt-vejledningen": "lugtvejledningen",
    "jordvarme-bekendtgørelsen": "jordvarmebekendtgørelsen",
    "stan-dardvilkårsbekendtgørelsen": "standardvilkårsbekendtgørelsen",
    "affaldsforbræn-dingsbekendtgørelsen": "affaldsforbrændingsbekendtgørelsen",
    "affaldsforbrændings-bekendtgørelsen": "affaldsforbrændingsbekendtgørelsen",
    "affaldsafbrændingsbekendtgørelsen": "affaldsforbrændingsbekendtgørelsen",
    "restprodukt-bekendtgørelsen": "restproduktbekendtgørelsen",
    "benzinstationbekendtgørelsen": "benzinstationsbekendtgørelsen",
    "biproduktsforordningen": "biproduktforordningen",
    "ramsar-konventionen": "ramsarkonventionen",
    "gødnings-anvendelsesbekendtgørelsen": "gødningsanvendelsesbekendtgørelsen",
    "jord-bekendtgørelsen": "jordbekendtgørelsen",
    "olietanksbekendtgørelsen": "olietankbekendtgørelsen",
    "affalds-rammedirektivet": "affaldsrammedirektivet",
    "privatvejloven": "privatvejsloven",
    "saltholm-bekendtgørelsen": "saltholmbekendtgørelsen",
    "efterafgrøde-bekendtgørelsen": "efterafgrødebekendtgørelsen",
    "hegnloven": "hegnsloven",
    "ied-direktivet": "ie-direktivet",
    "brøndborerbekendtgørelsen": "brøndborebekendtgørelsen",
    "fiskvandsdirektivet": "fiskevandsdirektivet",
    "landplansdirektivet": "landsplandirektivet",
    "darnbrugsbekendtgørelsen": "dambrugsbekendtgørelsen",
    "hsudyrgødningsbekendtgørelsen": "husdyrgødningsbekendtgørelsen",
    "kvalitets-bekendtgørelsen": "kvalitetsbekendtgørelsen",
    "maturbeskyttelsesloven": "naturbeskyttelsesloven",
    "miljogodkendelsesvejledningen": "miljøgodkendelsesvejledningen",
    "miljøbeskyttelsealoven": "miljøbeskyttelsesloven",
    "miljøbeskytttelsesloven": "miljøbeskyttelsesloven",
    "miljøbskyttelsesloven": "miljøbeskyttelsesloven",
    "miløbeskyttelsesloven": "miljøbeskyttelsesloven",
    "jøbeskyttelsesloven": "miljøbeskyttelsesloven",
    "miljøvurderigsloven": "miljøvurderingsloven",
    "milljøvurderingsloven": "miljøvurderingsloven",
    "riskobekendtgørelsen": "risikobekendtgørelsen",
    "spildvandsbekendtgørelsen": "spildevandsbekendtgørelsen",
    "supplementvejledningen": "supplementsvejledningen",
    "vandkvalitesbekendtgørelsen": "vandkvalitetsbekendtgørelsen",
    "vinmøllebekendtgørelsen": "vindmøllebekendtgørelsen",
}

#: Standardforkortelser for kendte retsakter (lagres på Retsakt.forkortelse)
FORKORTELSER: dict[str, str] = {
    "miljøbeskyttelsesloven": "MBL",
    "miljøvurderingsloven": "MVL",
    "havmiljøloven": "HML",
    "planloven": "PL",
    "naturbeskyttelsesloven": "NBL",
    "husdyrbrugloven": "HBL",
    "vandforsyningsloven": "VFL",
    "jordforureningsloven": "JFL",
    "råstofloven": "RL",
    "kystbeskyttelsesloven": "KBL",
    "vandløbsloven": "VLL",
    "forvaltningsloven": "FVL",
    "offentlighedsloven": "OFL",
    "miljøoplysningsloven": "MOL",
    "mfkn-loven": "MFKNL",
    "nmkn-loven": "NMKNL",
    "vvm-direktivet": "VVM",
    "smv-direktivet": "SMV",
    "ie-direktivet": "IED",
    "vandrammedirektivet": "VRD",
}

#: Forkortelser og korte aliaser (bruges ved eksplicit opslag via normalize_retsakt_navn / queries)
KORT_ALIAS: dict[str, str] = {
    "mbl": "miljøbeskyttelsesloven",
    "mvl": "miljøvurderingsloven",
    "vvm": "miljøvurderingsloven",
    "vvm-loven": "miljøvurderingsloven",
    "hml": "havmiljøloven",
    "nbl": "naturbeskyttelsesloven",
    "husdyrbrugsloven": "husdyrbrugloven",
    "hbl": "husdyrbrugloven",
    "jfl": "jordforureningsloven",
    "vfl": "vandforsyningsloven",
    "vll": "vandløbsloven",
    "kbl": "kystbeskyttelsesloven",
    "rl": "råstofloven",
    "fvl": "forvaltningsloven",
    "ofl": "offentlighedsloven",
    "mol": "miljøoplysningsloven",
    "pl": "planloven",
    "vvm-bek": "vvm-bekendtgørelsen",
    "vvm-bekendtgørelse": "vvm-bekendtgørelsen",
    "habitatbek": "habitatbekendtgørelsen",
    "mfkn-loven": "mfkn-loven",
    "mfknl": "mfkn-loven",
    "nmkn-loven": "nmkn-loven",
    "nmknl": "nmkn-loven",
    "klagenævnsloven": "mfkn-loven",
    "ied": "ie-direktivet",
    "vrd": "vandrammedirektivet",
}

#: Kobling fra portalens Lovomraade.navn til de centrale abstrakte retsakter (HOVEDRETSAKT)
LOVOMRAADE_HOVEDRETSAKT: dict[str, tuple[str, ...]] = {
    "Havmiljøloven": ("havmiljøloven",),
    "Miljøbeskyttelsesloven": ("miljøbeskyttelsesloven",),
    "Miljøvurdering af konkrete projekter": ("miljøvurderingsloven",),
    "Miljøvurdering af planer og programmer": ("miljøvurderingsloven",),
    "Husdyrbrugloven": ("husdyrbrugloven",),
    "Jordforureningsloven": ("jordforureningsloven",),
    "Kystbeskyttelsesloven": ("kystbeskyttelsesloven",),
    "Miljømålsloven og vandplanlægningsloven": ("miljømålsloven", "vandplanlægningsloven"),
    "NBL - beskyttede naturtyper": ("naturbeskyttelsesloven",),
    "NBL - beskyttelseslinier": ("naturbeskyttelsesloven",),
    "NBL - fredningsområdet": ("naturbeskyttelsesloven",),
    "NBL - øvrige": ("naturbeskyttelsesloven",),
    "Råstofloven": ("råstofloven",),
    "Skovloven": ("skovloven",),
    "Vandforsyningsloven": ("vandforsyningsloven",),
    "Vandløbsloven": ("vandløbsloven",),
    "Aktindsigt": ("offentlighedsloven", "miljøoplysningsloven"),
}

#: Historiske retsaktsafløsninger: (ældre_key, nyere_key, år)
RETSAKT_AFLOEST_AF: tuple[tuple[str, str, int], ...] = (
    ("vvm-bekendtgørelsen", "miljøvurderingsloven", 2017),
    ("nmkn-loven", "mfkn-loven", 2017),
)

#: direktiv-/forordningsnummer (som "92/43", suffix fjernet) -> key
EU_NUMRE: dict[str, str] = {
    "2011/92": "vvm-direktivet", "85/337": "vvm-direktivet", "2014/52": "vvm-direktivet",
    "97/11": "vvm-direktivet", "2003/35": "vvm-direktivet",
    "2001/42": "smv-direktivet",
    "92/43": "habitatdirektivet",
    "2009/147": "fuglebeskyttelsesdirektivet", "79/409": "fuglebeskyttelsesdirektivet",
    "2000/60": "vandrammedirektivet",
    "2008/56": "havstrategidirektivet",
    "2010/75": "ie-direktivet",
    "2006/118": "grundvandsdirektivet",
    "2003/4": "miljøoplysningsdirektivet",
    "2008/98": "affaldsdirektivet",
    "2008/105": "miljøkvalitetsdirektivet",
    "91/271": "byspildevandsdirektivet",
    "2004/35": "miljøansvarsdirektivet",
    "2012/18": "seveso-direktivet",
}

# ---------------------------------------------------------------------------
# Titler (efter "om "): (key, regex). Bruges til "lov om X" og fodnote-titler.
# Mere specifikke først.
# ---------------------------------------------------------------------------

LOV_TITLER: list[tuple[str, str]] = [
    ("miljøvurderingsloven",
     r"miljøvurdering(?:er)?(?:\s+af\s+planer\s+og\s+programmer(?:\s+og\s+af\s+konkrete\s+projekter)?)?(?:\s*\(VVM\))?"),
    ("miljøbeskyttelsesloven", r"miljøbeskyttelse"),
    ("havmiljøloven", r"beskyttelse\s+af\s+havmiljøet"),
    ("planloven", r"planlægning"),
    ("naturbeskyttelsesloven", r"naturbeskyttelse"),
    ("husdyrbrugloven",
     r"(?:husdyrbrug(?:\s+og\s+anvendelse\s+af\s+gødning(?:\s+m\.?\s?v\.?)?)?|miljøgodkendelse\s+m\.?\s?v\.?\s+af\s+husdyrbrug)"),
    ("vandforsyningsloven", r"vandforsyning"),
    ("jordforureningsloven", r"forurenet\s+jord"),
    ("råstofloven", r"råstoffer"),
    ("kystbeskyttelsesloven", r"kystbeskyttelse"),
    ("vandløbsloven", r"vandløb"),
    ("vandplanlægningsloven", r"vandplanlægning"),
    ("miljømålsloven", r"miljømål"),
    ("forvaltningsloven", r"offentlig\s+forvaltning"),
    ("offentlighedsloven", r"offentlighed\s+i\s+forvaltningen"),
    ("miljøoplysningsloven",
     r"(?:aktindsigt\s+i\s+miljøoplysninger|offentlighedens\s+adgang\s+til\s+miljøoplysninger|miljøoplysninger)"),
    ("mfkn-loven", r"Miljø-\s+og\s+Fødevareklagenævnet"),
    ("nmkn-loven", r"Natur-\s+og\s+Miljøklagenævnet"),
    ("kommunestyrelsesloven", r"kommunernes\s+styrelse"),
    ("forvaltningsloven", r"forvaltningsloven"),
    ("grundloven", r"Danmarks\s+Riges\s+Grundlov"),
    ("arbejdsmiljøloven", r"arbejdsmiljø"),
    ("fiskeriloven", r"fiskeri\s+og\s+fiskeopdræt"),
    ("skovloven", r"skove"),
    ("jagtloven", r"jagt\s+og\s+vildtforvaltning"),
]

BEK_TITLER: list[tuple[str, str]] = [
    ("gebyrbekendtgørelsen", r"gebyr\s+for\s+indbringelse\s+af\s+klager"),
    ("klapbekendtgørelsen", r"(?:bypass,\s+nyttiggørelse\s+og\s+klapning|klapning)"),
    ("indsatsbekendtgørelsen", r"indsatsprogram(?:mer|met)?\s+for\s+vandområdedistrikter"),
    ("miljømålsbekendtgørelsen",
     r"(?:fastlæggelse\s+af\s+)?miljø-?\s?mål\s+for\s+(?:overfladevand\w*|overfalde\w*|vandområder|vandløb)"),
    ("miljøvurderingsbekendtgørelsen", r"miljøvurdering\s+af\s+planer\s+og\s+programmer"),
    ("standardvilkårsbekendtgørelsen", r"standardvilkår"),
    ("deponeringsbekendtgørelsen", r"deponeringsanlæg"),
    ("jordvarmebekendtgørelsen", r"jordvarmeanlæg"),
    ("udpegningsbekendtgørelsen", r"udpegning\s+af\s+drikkevandsressourcer"),
    ("bnbo-bekendtgørelsen", r"vurdering\s+af\s+boringsnære\s+beskyttelsesområder"),
    ("restproduktbekendtgørelsen", r"anvendelse\s+af\s+restprodukter"),
    ("kvalitetsbekendtgørelsen", r"kvalitetskrav\s+til\s+miljømålinger"),
    ("miljøaktivitetsbekendtgørelsen", r"miljøregulering\s+af\s+visse\s+aktiviteter"),
    ("habitatbekendtgørelsen",
     r"(?:udpegning\s+og\s+)?administration\s+af\s+internationale\s+naturbeskyttelses-?\s?områder"),
    ("vindmøllebekendtgørelsen", r"støj\s+fra\s+vindmøller"),
    ("listebekendtgørelsen", r"godkendelsespligtig\s+virksomhed"),
    ("artsfredningsbekendtgørelsen", r"fredning\s+af\s+visse\s+dyre-\s+og\s+plantearter"),
    ("husdyrbrugsbekendtgørelsen", r"tilladelse\s+og\s+godkendelse\s+m\.?\s?v\.?\s+af\s+husdyrbrug"),
    ("samordningsbekendtgørelsen", r"samordning\s+af\s+miljøvurderinger"),
    ("havbrugsbekendtgørelsen", r"etablering\s+og\s+drift\s+af\s+havbrug"),
    ("vvm-bekendtgørelsen", r"vurdering\s+af\s+visse\s+offentlige\s+og\s+private\s+anlægs\s+virkning\s+på\s+miljøet"),
    ("miljøgodkendelsesbekendtgørelsen", r"(?:miljøgodkendelse\s+m\.?\s?v\.?\s+af\s+listevirksomhed|godkendelse\s+af\s+listevirksomhed)"),
    ("husdyrgødningsbekendtgørelsen", r"erhvervsmæssigt\s+dyrehold"),
    ("spildevandsbekendtgørelsen", r"spildevandstilladelser"),
    ("udledningsbekendtgørelsen",
     r"(?:(?:miljø)?kvalitetskrav\s+for\s+vandområder\s+og\s+krav\s+til\s+udledning|krav\s+til\s+udledning\s+af\s+(?:visse\s+)?forurenende\s+stoffer)"),
    ("affaldsbekendtgørelsen", r"affald"),
]

_LOV_TITEL_RES = [(k, re.compile(r"(?i:" + p + r")(?![\wæøåÆØÅ])")) for k, p in LOV_TITLER]
_BEK_TITEL_RES = [(k, re.compile(r"(?i:" + p + r")(?![\wæøåÆØÅ])")) for k, p in BEK_TITLER]


def titel_til_key(titel: str | None, udgavetype: str) -> str | None:
    """'om beskyttelse af havmiljøet' (LBK) -> 'havmiljøloven'. VEJ/CIR/DIR -> None."""
    if not titel:
        return None
    t = titel.strip()
    t = re.sub(r"^(?:om|vedrørende)\s+(?:(?:lov|bekendtgørelse)\s+om\s+)?", "", t, flags=re.I)
    if udgavetype in ("LBK", "LOV"):
        tabel = _LOV_TITEL_RES
    elif udgavetype == "BEK":
        tabel = _BEK_TITEL_RES
    else:
        return None
    for key, rx in tabel:
        if rx.match(t):
            return key
    return None


# ---------------------------------------------------------------------------
# Ordnormalisering
# ---------------------------------------------------------------------------

_GEN_TO_DEF = (
    ("lovens", "loven"), ("bekendtgørelsens", "bekendtgørelsen"), ("direktivets", "direktivet"),
    ("konventionens", "konventionen"), ("forordningens", "forordningen"), ("vejledningens", "vejledningen"),
)
_INDEF_TO_DEF = (
    ("lov", "loven"), ("bekendtgørelse", "bekendtgørelsen"), ("direktiv", "direktivet"),
    ("konvention", "konventionen"), ("forordning", "forordningen"), ("vejledning", "vejledningen"),
)
_TYPE_BY_ENDING = (
    ("loven", _L), ("bekendtgørelsen", _B), ("direktivet", _D),
    ("konventionen", _K), ("forordningen", "forordning"), ("vejledningen", _A),
)

#: Præfikser der ikke er retsaktsnavne ("lovbekendtgørelsen", "ændringsloven" ...)
STOP_PRAEFIKS = {
    "", "lov", "ændrings", "ændring", "forslags", "samme", "denne", "nævnte", "ovennævnte", "gældende",
    "eu", "ef", "nuværende", "tidligere", "daværende", "oprindelige", "rammelov", "rets", "bekendtgørelses",
    "lovbekendtgørelses", "lovbekendtgørelse", "ændringslov", "grund-", "hoved", "særlov", "særlove",
    "vejlednings", "vejledning", "klage", "klages", "høring", "hørings", "anden", "andre", "pågældende", "relevante", "øvrige",
}

# Hele ord der aldrig er retsakter
STOP_ORD = {
    "lovbekendtgørelsen", "lovbekendtgørelse", "ændringsloven", "ændringslov", "forslagsloven",
    "høringsloven", "bekendtgørelsesloven", "lovændringsloven", "lovebekendtgørelsen", "ningsloven",
}


def _til_bestemt(w: str) -> str:
    for gen, bes in _GEN_TO_DEF:
        if w.endswith(gen):
            return w[: -len(gen)] + bes
    for ind, bes in _INDEF_TO_DEF:
        if w.endswith(ind):
            return w[: -len(ind)] + bes
    return w


def type_for_key(key: str) -> str:
    if key in RETSAKTER:
        return RETSAKTER[key][1]
    if key.startswith("direktiv-"):
        return _D
    if key.startswith("forordning-"):
        return "forordning"
    for ending, typ in _TYPE_BY_ENDING:
        if key.endswith(ending):
            return typ
    return _A


def pretty_navn(key: str) -> str:
    if key in RETSAKTER:
        return RETSAKTER[key][0]
    if key.startswith("direktiv-") or key.startswith("forordning-"):
        typ, nr = key.split("-", 1)
        return f"{typ.capitalize()} {nr}"
    return key[:1].upper() + key[1:]


def forkortelse_for_key(key: str) -> str | None:
    return FORKORTELSER.get(key)


def normalize_ord(word: str) -> str | None:
    """Ét sammensat retsaktsord ('Miljøbeskyttelseslovens', 'VVM-direktivets') -> key; None hvis støj."""
    w = word.strip().lower().strip(".,;:()")
    w = re.sub(r"^(?:ef|eu|ec)-", "", w)
    w = _til_bestemt(w)
    if w in STOP_ORD:
        return None
    if "-" in w and w not in RETSAKTER and w not in ALIAS:
        # afstavningsartefakter: "miljøbeskyttel-sesloven", "vandramme-direktivet"
        flat = w.replace("-", "")
        if flat in RETSAKTER or flat in ALIAS:
            w = flat
    for ending, _t in _TYPE_BY_ENDING:
        if w.endswith(ending):
            praefiks = w[: -len(ending)].rstrip("-")
            if len(praefiks) < 3 or praefiks in STOP_PRAEFIKS:
                return None
            break
    else:
        return None
    return ALIAS.get(w, w)


def eu_key(nummer: str, typ: str = "direktiv") -> str:
    """'92/43' (suffix valgfrit) -> 'habitatdirektivet'; ukendt -> 'direktiv-2012/99'."""
    n = re.match(r"\s*(\d{2,4}/\d{1,4})", nummer)
    base = n.group(1) if n else nummer.strip()
    if base.startswith("99/"):  # fra 1999 har EU-retsakter firecifret årstal
        base = "19" + base
    if base in EU_NUMRE and typ == "direktiv":
        return EU_NUMRE[base]
    return f"{typ}-{base}"


_EU_RE = re.compile(
    r"(?i:direktiv|forordning)(?:et|en)?\s*(?:\(\s*(?:EU|EF|EØF)\s*\)\s*)?(?:nr\.?\s*)?(\d{2,4}/\d{1,4})"
)


def normalize_retsakt_navn(name: str) -> tuple[str, str, str] | None:
    """Fælles implementering bag laws.normalize_retsakt."""
    s = re.sub(r"\[\d+\]", "", name or "").strip()
    if not s:
        return None
    low = s.lower()
    if low in KORT_ALIAS:
        key = KORT_ALIAS[low]
        return key, pretty_navn(key), type_for_key(key)
    m = _EU_RE.search(s)
    if m:
        typ = "forordning" if low.find("forordning") != -1 and low.find("direktiv") == -1 else "direktiv"
        key = eu_key(m.group(1), typ)
        return key, pretty_navn(key), type_for_key(key)
    bare = re.fullmatch(r"(\d{2,4}/\d{1,4})(?:/(?:EU|EF|EØF|EEC))?", s, flags=re.I)
    if bare and bare.group(1) in EU_NUMRE:
        key = EU_NUMRE[bare.group(1)]
        return key, pretty_navn(key), type_for_key(key)
    # "lov om X" / "bekendtgørelse om X"
    tm = re.match(r"(?i)(lov(?:bekendtgørelse)?|bekendtgørelse)\s+om\s+(.*)$", s)
    if tm:
        typ = "LBK" if tm.group(1).lower().startswith("lov") else "BEK"
        key = titel_til_key("om " + tm.group(2), typ)
        if key:
            return key, pretty_navn(key), type_for_key(key)
        return None
    # enkeltord (evt. "samme lov" afvises)
    if re.fullmatch(r"[\wæøåÆØÅ-]+", s):
        key = normalize_ord(s)
        if key:
            return key, pretty_navn(key), type_for_key(key)
        return None
    # direkte nøgle med mellemrum, fx "Lov om Miljø- og Fødevareklagenævnet"
    return None
