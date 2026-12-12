"""Kontrollerede vokabularer og regelsæt til authority/outcome/topics/areas.

Alt her er data (regex-lister, tabeller), så taksonomien kan justeres uden at røre logikken.
Se docs/DESIGN.md §4.3 (udfald), §4.4 (emner).
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

# ---------------------------------------------------------------------------
# Udfald (§4.3)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class UdfaldDef:
    navn: str
    medhold_for_klager: bool | None
    #: 'realitet' | 'formalitet' | 'processuel' | 'andet'
    kategori: str = "realitet"
    #: mønstre der kun matches i titlen (i angiven rækkefølge, mest specifikke først)
    titel: tuple[str, ...] = ()
    #: mønstre for verber i nævnets afgørelsessætning (indledning/brødtekst)
    verbum: tuple[str, ...] = ()
    #: tillades "…og <mønster>" midt i titlen (ellers kun ved titlens/linjens start)
    midt_i_titel: bool = False


_OPS = r"opsættende\s+virkning"

# Rækkefølgen er vigtig: specifikke mønstre først (de "forbruger" den matchede tekst).
# medhold_for_klager er kun True/False for realitetsudfald (så formalitet og processuelle
# delafgørelser som opsættende virkning/genoptagelse ikke forvrænger medholdsandelen).
UDFALD: tuple[UdfaldDef, ...] = (
    UdfaldDef(
        "Afslag på opsættende virkning", None, "processuel",
        titel=(
            r"afslag\s+på\s+(?:anmodning\s+om\s+)?(?:at\s+tillægge\s+klage\w*\s+)?(?:(?:ophævelse|bortfald)\s+af\s+)?" + _OPS,
            r"delafgørelse\s+(?:om\s+)?(?:afslag\s+på\s+)?" + _OPS,
        ),
        verbum=(
            r"meddeler\s+afslag\s+på\s+(?:anmodning(?:en)?\s+om\s+)?(?:at\s+tillægge\b|(?:ophævelse|bortfald)\s+af\s+" + _OPS + r"|" + _OPS + r")",
            r"tillægger\s+ikke\s+(?:klage\w*\s+)?" + _OPS,
            r"giver\s+ikke\s+" + _OPS,
            r"afslår\s+(?:anmodningen\s+om\s+)?(?:at\s+tillægge\s+klage\w*\s+)?" + _OPS,
        ),
    ),
    UdfaldDef(
        "Afslag på genoptagelse", None, "processuel",
        titel=(r"afslag\s+på\s+(?:anmodning\s+om\s+|begæring\s+om\s+)?genoptagelse",),
        verbum=(
            r"meddeler\s+afslag\s+på\s+(?:anmodning\s+om\s+|begæring\s+om\s+)?genoptagelse",
            r"genoptager\s+ikke",
            r"afslår\s+(?:anmodningen\s+om\s+)?(?:at\s+)?genoptage",
        ),
    ),
    UdfaldDef(
        "Opsættende virkning tillagt", None, "processuel",
        titel=(
            r"(?:tillæggelse\s+af|tilladelse\s+til|tillagt|meddelelse\s+af|med)?\s*" + _OPS,
        ),
        verbum=(
            r"tillægger\s+(?:klage\w*\s+)?" + _OPS,
            r"giver\s+" + _OPS,
            r"meddeler\s+" + _OPS,
            r"imødekommer\s+(?:anmodningen\s+om\s+)?" + _OPS,
        ),
    ),
    UdfaldDef(
        "Genoptagelse", None, "processuel",
        titel=(r"genoptagelse", r"genoptager"),
        verbum=(r"genoptager\b(?!\s+ikke)", r"imødekommer\s+(?:anmodningen\s+om\s+)?genoptagelse"),
    ),
    UdfaldDef(
        "Ophævelse og hjemvisning", True, "realitet",
        titel=(r"ophævelse\s+og\s+hjemvisning", r"ophævelse\s*/\s*hjemvisning"),
        verbum=(
            r"ophæv(?:er|ede)\b.{0,500}?\bog\s+hjemvis(?:er|te)\b",
            r"hjemvis(?:er|te)\b.{0,500}?\bog\s+ophæv(?:er|ede)\b",
        ),
        midt_i_titel=True,
    ),
    UdfaldDef(
        "Stadfæstelse med ændring", True, "realitet",
        titel=(
            r"stadfæstelse\s+(?:af\b[^,]*?\s+)?(?:med|og)\s+(?:følgende\s+)?(?:ændring|præcisering|tilføjelse|ændrede)\w*",
            r"delvis\s+stadfæstelse",
        ),
        verbum=(
            r"stadfæst(?:er|ede)\b.{0,500}?\bmed\s+(?:følgende|den\s+ændring|nedenstående|de\s+ændring|nogle\s+ændring|en\s+ændring|ændring|præcisering|tilføjelse)\w*",
            r"stadfæst(?:er|ede)\b.{0,500}?\bmed\s+(?:ændring|ændringer|ændrede)\w*",
        ),
        midt_i_titel=True,
    ),
    UdfaldDef(
        "Stadfæstelse", False, "realitet",
        titel=(r"stadfæstelse",),
        verbum=(r"stadfæst(?:er|ede)\b", r"tiltræder\b(?:\s+\w+){0,3}\s+afgørelse"),
        midt_i_titel=True,
    ),
    UdfaldDef(
        "Hjemvisning", True, "realitet",
        titel=(r"hjemvisning", r"hjemvist"),
        verbum=(r"hjemvis(?:er|te)\b",),
        midt_i_titel=True,
    ),
    UdfaldDef(
        "Ophævelse", True, "realitet",
        titel=(r"ophævelse", r"ophævet"),
        verbum=(r"ophæv(?:er|ede)\b",),
        midt_i_titel=True,
    ),
    UdfaldDef(
        "Delvist medhold", True, "realitet",
        titel=(r"delvist\s+medhold", r"delvis\s+medhold", r"medhold\s+i\s+klagen\s+delvist"),
        verbum=(r"giver\s+delvist\s+medhold", r"giver\s+delvis\s+medhold", r"gav\s+delvist\s+medhold"),
        midt_i_titel=True,
    ),
    UdfaldDef(
        "Ikke medhold", False, "realitet",
        titel=(r"ikke\s+medhold", r"afslag\s+på\s+(?:at\s+give\s+)?medhold"),
        verbum=(r"giver\s+ikke\s+medhold", r"gav\s+ikke\s+medhold", r"kan\s+ikke\s+give\s+(?:klager\w*\s+)?medhold", r"kan\s+ikke\s+tage\s+klagen\s+til\s+følge", r"kan\s+ikke\s+imødekomme\s+klagen", r"giver\s+ikke\s+klager\w*\s+medhold"),
        midt_i_titel=True,
    ),
    UdfaldDef(
        "Medhold", True, "realitet",
        titel=(r"medhold",),
        verbum=(r"(?:giver|kan\s+give)\s+(?:klager\w*\s+)?medhold", r"gav\s+(?:klager\w*\s+)?medhold"),
        midt_i_titel=True,
    ),
    UdfaldDef(
        "Ændring", True, "realitet",
        titel=(r"ændring\s+af\s+(?:afgørelse|kommunens|styrelsens|amtets)", r"ændret\s+afgørelse"),
        verbum=(r"ændr(?:er|ede)\s+(?:\w+\s+){0,3}afgørelse",),
    ),
    UdfaldDef(
        "Afvisning", None, "formalitet",
        titel=(r"afvisning", r"afvist"),
        verbum=(
            r"afvis(?:er|te)\b",
            r"realitetsbehandler\s+ikke",
            r"kan\s+ikke\s+realitetsbehandle",
            r"tager\s+ikke\s+klage\w*\s+under\s+behandling",
        ),
        midt_i_titel=True,
    ),
    UdfaldDef(
        "Nægtelse", None, "formalitet",
        titel=(r"nægtelse", r"afslag\s+på\s+(?!anmodning\s+om\s+(?:genopt|opsætt))(?:udtræden|at\s+behandle)"),
        verbum=(r"nægter\b",),
    ),
    UdfaldDef(
        "Ugyldighed", True, "realitet",
        titel=(r"ugyldig\w*",),
        verbum=(r"erklærer\b.{0,300}?\bugyldig\w*", r"er\s+ugyldig\b"),
    ),
    UdfaldDef(
        "Sagen henlagt/bortfaldet", None, "processuel",
        titel=(r"henlæg\w+", r"bortfald\w*"),
        verbum=(r"henlægger\b", r"henlagde\b", r"sagen\s+er\s+(?:bortfaldet|henlagt)", r"klagen\s+er\s+(?:bortfaldet|trukket)", r"bortfalder\b"),
        midt_i_titel=True,
    ),
    UdfaldDef("Andet", None, "andet"),
)

#: Passive/upersonlige slutninger i ældre afgørelser ("Klagen afvises.", "Afgørelsen stadfæstes.")
#: — kun brugt på afgørelsens afsluttende afsnit. Rækkefølge: specifikke først.
UDFALD_PASSIV: tuple[tuple[str, str], ...] = (
    ("Ophævelse og hjemvisning", r"\bophæves\s+og\s+(?:sagen\s+)?hjemvises\b|\bhjemvises\s+og\s+ophæves\b"),
    ("Stadfæstelse med ændring", r"\bstadfæstes\s+med\s+(?:følgende\s+)?(?:ændring|præcisering|tilføjelse)\w*"),
    ("Afvisning", r"\bafvises\b|\bmå\s+(?:derfor\s+|herefter\s+)?afvise\b|besluttet\s+at\s+afvise\b"),
    ("Sagen henlagt/bortfaldet", r"\b(?:sagen|klagen)\s+er\s+(?:hermed\s+)?(?:bortfaldet|henlagt)\b|\bnævnet\s+foretager\s+sig\s+ikke\s+mere\b|\bsom\s+værende\s+uaktuel\b|\bhenlægges\b|\bsagen\s+bortfalder\b"),
    ("Delvist medhold", r"\btages\s+delvist\s+til\s+følge\b|\bgives\s+delvist\s+medhold\b"),
    ("Ikke medhold", r"\btages\s+ikke\s+til\s+følge\b|\bgives\s+ikke\s+medhold\b|\bikke\s+(?:kan\s+)?gives\s+medhold\b|\bkan\s+(?:\w+\s+){0,2}ikke\s+gives\s+medhold\b|\bfår\s+ikke\s+medhold\b"),
    ("Medhold", r"(?<!ikke )\btages\s+til\s+følge\b|(?<!ikke )(?<!ikke kan )\bgives\s+medhold\b"),
    ("Stadfæstelse", r"\bstadfæstes\b"),
    ("Ophævelse", r"\bophæves\b"),
    ("Hjemvisning", r"\bhjemvises\b"),
    ("Ændring", r"\b(?:afgørelsen|godkendelsen|tilladelsen|påbuddet)\s+ændres\b"),
)

UDFALD_BY_NAVN: dict[str, UdfaldDef] = {u.navn: u for u in UDFALD}
MEDHOLD_FOR_KLAGER: dict[str, bool | None] = {u.navn: u.medhold_for_klager for u in UDFALD}
UDFALD_KATEGORI: dict[str, str] = {u.navn: u.kategori for u in UDFALD}

# Udfald der ophæver/erstatter "svagere" udfald når begge er fundet i samme afgørelse
UDFALD_DOMINERER: dict[str, tuple[str, ...]] = {
    "Ophævelse og hjemvisning": ("Ophævelse", "Hjemvisning"),
    "Stadfæstelse med ændring": ("Stadfæstelse", "Ændring"),
    "Delvist medhold": ("Medhold",),
    "Afslag på opsættende virkning": ("Afvisning",),
}


def normalize_udsteder(udsteder: str | None) -> str | None:
    """Normalisér klagenævnsnavn til fast kode ('MFKN', 'NMKN', 'NKN', 'MKN', 'FKN', 'PKN')."""
    if not udsteder:
        return None
    low = re.sub(r"\s+", " ", udsteder.strip().lower())
    if low in ("mfkn", "nmkn", "nkn", "mkn", "fkn", "pkn"):
        return low.upper()
    if "miljø" in low and "fødevare" in low:
        return "MFKN"
    if "natur" in low and "miljø" in low:
        return "NMKN"
    if "naturklage" in low:
        return "NKN"
    if "miljøklage" in low:
        return "MKN"
    if "fødevareklage" in low:
        return "FKN"
    if "planklage" in low:
        return "PKN"
    return None

#: Nævnets navn som subjekt (flere generationer af klagenævnet)
NAEVN_RX = (
    r"(?:Miljø-\s*og\s*Fødevareklagenævne\w*|Natur-\s*og\s*Miljøklagenævne\w*|(?:Miljø|Natur|Plan|Fødevare)klagenævne\w*|"
    r"Naturklagenævnet|Nævnet|nævnet|NKN\b|MKN\b|NMKN\b|MFKN\b)"
)

#: Indledende vendinger før nævnets afgørelsessætning ("På denne baggrund stadfæster …")
SAETNINGSSTART_RX = r"(?:(?:På\s+denne\s+baggrund|Herefter|Som\s+følge\s+heraf|Samlet\s+set|Nævnet\s+(?:finder|har\s+besluttet)\s+(?:herefter\s+)?at)[,\s]+)?"
_VERBSTEM = r"(?:ophæv|stadfæst|ændr|hjemvis|giv|gav|kan\s+(?:ikke\s+)?(?:give|tage|imødekomme)|afvis|genopt|meddel|tillægg|tiltræd|nægt|henlæg|imødekom|erklær)"
NAEVN_VERB_RX = SAETNINGSSTART_RX + r"(?:" + NAEVN_RX + r"\s+)?" + _VERBSTEM

# ---------------------------------------------------------------------------
# Myndigheder
# ---------------------------------------------------------------------------

#: (type, regex mod lowercase navn) — første match vinder
MYNDIGHEDSTYPER: tuple[tuple[str, str], ...] = (
    ("fredningsnaevn", r"^fredningsnævn"),
    ("region", r"^region\b"),
    ("amt", r"\bamt$|^amtet\b|amtsråd|amtskommune"),
    ("kommune", r"kommune$|regionskommune$|^kommunalbestyrelsen\b|^byråd|^byrådet\b|^magistrat"),
    ("direktorat", r"direktorat(?:et)?$"),
    ("styrelse", r"styrelse(?:n)?$|^styrelsen\s+for\b|^miljøstyrelsen\b|^skov-?\s+og\s+naturstyrelsen\b"),
    ("ministerium", r"ministerie(?:t)?$|^ministeriet\b|departement(?:et)?$"),
)

#: Genitiv-endelser på hele ord der fjernes (ord i lowercase → grundform)
GENITIV_ORD: dict[str, str] = {
    "kommunes": "kommune", "kommunens": "kommune", "kommuners": "kommuner", "regionskommunes": "regionskommune", "amts": "amt",
    "styrelsens": "styrelsen", "direktoratets": "direktoratet", "ministeriets": "ministeriet",
    "departementets": "departementet", "nævnets": "nævnet", "udvalgets": "udvalget",
    "rådets": "rådet", "centrets": "centret", "instituttets": "instituttet",
    "forvaltningens": "forvaltningen", "kommunalbestyrelsens": "kommunalbestyrelsen",
    "byrådets": "byrådet", "amtsråds": "amtsråd", "amtsrådets": "amtsrådet",
}

#: Pæne regionnavne (genitiv strippes til disse)
REGIONER = ("Region Hovedstaden", "Region Sjælland", "Region Syddanmark", "Region Midtjylland", "Region Nordjylland")

# ---------------------------------------------------------------------------
# Kommuner (98) + historiske amter
# ---------------------------------------------------------------------------

KOMMUNER: tuple[str, ...] = (
    "Aabenraa", "Aalborg", "Aarhus", "Albertslund", "Allerød", "Assens", "Ballerup", "Billund", "Bornholm",
    "Brøndby", "Brønderslev", "Dragør", "Egedal", "Esbjerg", "Faaborg-Midtfyn", "Fanø", "Favrskov", "Faxe",
    "Fredensborg", "Fredericia", "Frederiksberg", "Frederikshavn", "Frederikssund", "Furesø", "Gentofte",
    "Gladsaxe", "Glostrup", "Greve", "Gribskov", "Guldborgsund", "Haderslev", "Halsnæs", "Hedensted",
    "Helsingør", "Herlev", "Herning", "Hillerød", "Hjørring", "Holbæk", "Holstebro", "Horsens", "Hvidovre",
    "Høje-Taastrup", "Hørsholm", "Ikast-Brande", "Ishøj", "Jammerbugt", "Kalundborg", "Kerteminde", "Kolding",
    "København", "Køge", "Langeland", "Lejre", "Lemvig", "Lolland", "Lyngby-Taarbæk", "Læsø", "Mariagerfjord",
    "Middelfart", "Morsø", "Norddjurs", "Nordfyn", "Nyborg", "Næstved", "Odder", "Odense", "Odsherred",
    "Randers", "Rebild", "Ringkøbing-Skjern", "Ringsted", "Roskilde", "Rudersdal", "Rødovre", "Samsø",
    "Silkeborg", "Skanderborg", "Skive", "Slagelse", "Solrød", "Sorø", "Stevns", "Struer", "Svendborg",
    "Syddjurs", "Sønderborg", "Thisted", "Tønder", "Tårnby", "Vallensbæk", "Varde", "Vejen", "Vejle",
    "Vesthimmerland", "Viborg", "Vordingborg", "Ærø",
)
assert len(KOMMUNER) == 98, len(KOMMUNER)

#: Officielt kommunenavn (med genitiv/regionskommune) for dem hvor det afviger fra "<navn> Kommune"
KOMMUNE_OFFICIELT: dict[str, str] = {
    "København": "Københavns Kommune",
    "Nordfyn": "Nordfyns Kommune",
    "Vesthimmerland": "Vesthimmerlands Kommune",
    "Bornholm": "Bornholms Regionskommune",
}

#: Aliasser (lowercase) → kanonisk kommunenavn
KOMMUNE_ALIAS: dict[str, str] = {
    "århus": "Aarhus", "ålborg": "Aalborg", "åbenrå": "Aabenraa", "aabenraa": "Aabenraa", "faaborg-midtfyn": "Faaborg-Midtfyn",
    "fåborg-midtfyn": "Faaborg-Midtfyn", "københavns": "København", "nordfyns": "Nordfyn",
    "vesthimmerlands": "Vesthimmerland", "bornholms": "Bornholm", "bornholms regions": "Bornholm",
    "ringkøbing skjern": "Ringkøbing-Skjern", "høje taastrup": "Høje-Taastrup", "høje-tåstrup": "Høje-Taastrup",
    "lyngby taarbæk": "Lyngby-Taarbæk", "lyngby-tårbæk": "Lyngby-Taarbæk", "ikast brande": "Ikast-Brande",
    "frederiksberg": "Frederiksberg", "sønderborg": "Sønderborg",
}

AMTER: tuple[str, ...] = (
    "Københavns Amt", "Frederiksborg Amt", "Roskilde Amt", "Vestsjællands Amt", "Storstrøms Amt",
    "Bornholms Amt", "Fyns Amt", "Sønderjyllands Amt", "Ribe Amt", "Vejle Amt", "Ringkøbing Amt",
    "Århus Amt", "Viborg Amt", "Nordjyllands Amt",
)
# Ældre/andre kommuner der ikke findes i dag (sammenlægninger 2007) genkendes ikke som kommuner.

# ---------------------------------------------------------------------------
# Emner (§4.4): navn, kategori, mønstre (regex, case-insensitive, matches som delstreng)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class EmneDef:
    navn: str
    kategori: str  # "afgoerelsestype" | "aktivitet"
    moenstre: tuple[str, ...] = field(default_factory=tuple)


EMNER: tuple[EmneDef, ...] = (
    # --- afgørelsestype ---
    EmneDef("§ 25-tilladelse", "afgoerelsestype", (r"§\s*25[-\s]*tilladelse", r"\b§ 25-tilladelse")),
    EmneDef("screeningsafgørelse (ikke miljøvurderingspligt)", "afgoerelsestype", (
        r"miljøvurderingspligt", r"screening", r"ikke\s+(?:er\s+)?(?:omfattet\s+af\s+)?(?:krav\s+om\s+)?miljøvurdering",
        r"VVM[-\s]?pligt", r"VVM[-\s]?screening", r"ikke\s+(?:at\s+)?miljøvurdere", r"ikke\s+VVM",
        r"ikke\s+(?:er\s+)?omfattet\s+af\s+(?:reglerne|kravet|bestemmelserne)\s+(?:om|i)\s+(?:VVM|miljøvurdering)",
    )),
    EmneDef("miljøvurdering/miljørapport", "afgoerelsestype", (
        r"miljørapport", r"VVM[-\s]?redegørelse", r"VVM[-\s]?tilladelse", r"miljøkonsekvensrapport",
        r"miljøvurdering\s+af\s+(?:planer|lokalplan|kommuneplan|forslag)", r"(?<!krav\s)(?<!om\s)(?<!ikke\s)miljøvurderingen?\b(?!s)",
        r"\bSMV\b", r"VVM[-\s]?(?:vurdering|tillæg)", r"miljøvurderet",
    )),
    EmneDef("ikke-omfattet-afgørelse", "afgoerelsestype", (
        r"ikke\s+(?:er\s+)?omfattet\s+af\b", r"ikke\s+omfattet\b", r"er\s+ikke\s+godkendelsespligtig", r"ikke\s+godkendelsespligt",
        r"ikke\s+anmeldelsespligt",
    )),
    EmneDef("indirekte afgørelse", "afgoerelsestype", (r"indirekte\s+afgørelse",)),
    EmneDef("miljøgodkendelse", "afgoerelsestype", (
        r"miljøgodkend", r"godkendelse(?:r|n|s)?\b", r"husdyrgodkend", r"godkendt\b(?=\s+(?:efter|af\s+[a-zæøå]*\s*anlæg))",
        r"lokaliseringsgodkend", r"tillægsgodkend", r"revurdering\s+af\s+godkend",
    )),
    EmneDef("tilladelse", "afgoerelsestype", (r"(?<!§ 25-)(?<!§ 25)tilladelse(?!sbekendtgørelse)", r"klaptilladelse", r"tillad(?:t|er)\b")),
    EmneDef("påbud", "afgoerelsestype", (r"påbud", r"påbyd", r"påbudt")),
    EmneDef("forbud", "afgoerelsestype", (r"\bforbud", r"forbyd", r"forbudt")),
    EmneDef("afslag", "afgoerelsestype", (r"\bafslag(?!\s+på\s+(?:anmodning\s+om\s+)?(?:at\s+tillægge\s+)?(?:ophævelse\s+af\s+)?opsættende)", r"\bafslå", r"afslået")),
    EmneDef("dispensation", "afgoerelsestype", (r"dispensation", r"dispenser", r"undtagelse\s+fra")),
    EmneDef("tilsyn/håndhævelse", "afgoerelsestype", (r"tilsyn", r"håndhæv", r"tvangsbøde", r"politianmeld", r"administrativ\s+bøde")),
    EmneDef("lovliggørelse", "afgoerelsestype", (r"lovliggør", r"ulovlig\w*", r"retlig\s+lovliggørelse")),
    EmneDef("aktindsigt", "afgoerelsestype", (r"aktindsigt", r"offentlighedslov", r"miljøoplysning")),
    EmneDef("tilslutning/forsyningspligt", "afgoerelsestype", (r"tilslutningspligt", r"tilslutning\s+til", r"forsyningspligt")),
    # bølge 1: jordforurening, vandforsyning, NBL § 3, miljømål/vandplanlægning
    EmneDef("§ 8-tilladelse", "afgoerelsestype", (
        r"§\s*8[-\s]*tilladelse", r"tilladelse\s+efter\s+(?:jordforureningslovens|jfl\.?)\s+§\s*8\b",
        r"jordforureningslovens\s+§\s*8\b",
    )),
    EmneDef("kortlægning (V1/V2)", "afgoerelsestype", (
        r"kortlæg\w*\s+(?:på\s+)?vidensniveau", r"vidensniveau\s*[12]\b", r"\bV[12][-\s]?kortlæg", r"\bkortlægning(?:en)?\s+af\s+(?:ejendommen|arealet|grunden)",
        r"udtag\w*\s+af\s+kortlægning", r"(?:op|for)hold\w*\s+kortlægning", r"ophævelse\s+af\s+kortlægning",
    )),
    EmneDef("vandindvindingstilladelse", "afgoerelsestype", (
        r"(?:vand)?indvindingstilladelse", r"tilladelse\s+til\s+(?:at\s+)?(?:\w+\s+){0,2}(?:vand)?indvin",
        r"vandforsyningslovens\s+§\s*(?:20|26)\b", r"fornyelse\s+af\s+(?:indvindings|vandindvindings)",
    )),
    EmneDef("§ 3-beskyttelse (registrering/tilstandsændring)", "afgoerelsestype", (
        r"(?:er|var|blev)\s+(?:\w+\s+)?omfattet\s+af\s+(?:naturbeskyttelseslovens\s+)?§\s*3\b", r"§\s*3[-\s]?(?:registrering|beskyttelse|status)",
        r"tilstandsændring", r"beskyttet\s+efter\s+(?:naturbeskyttelseslovens\s+)?§\s*3\b", r"vejledende\s+registrering",
    )),
    # --- aktivitet / projekt ---
    EmneDef("klapning/havbundsmateriale", "aktivitet", (
        r"klap", r"havbundsmateriale", r"oprensningsmateriale", r"uddybning", r"søkabel", r"havbund",
    )),
    EmneDef("vindmøller", "aktivitet", (r"vindmøl", r"vindturbin", r"havvind", r"testmølle", r"møllepark", r"husstandsmølle", r"vindenergi")),
    EmneDef("solcelleanlæg", "aktivitet", (r"solcelle", r"solenergi", r"solfanger", r"solpark", r"solkraft")),
    EmneDef("husdyrbrug/biogas", "aktivitet", (
        r"husdyr", r"svinebrug", r"svinestald", r"kvægbrug", r"svineproduktion", r"slagtesvin", r"minkfarm", r"minkavl",
        r"pelsdyr", r"fjerkræ", r"\bbiogas", r"gylle", r"\bstald", r"dyreenhed", r"landbrug", r"ammoniak", r"malkekvæg", r"mink\b", r"kyllinge",
        r"ægproduktion", r"slagtekyllinge", r"gødning", r"ensilage", r"\bhestehold", r"svinehold", r"kvæg\b",
    )),
    EmneDef("spildevand/udledning", "aktivitet", (
        r"spildevand", r"udlednin", r"\bkloak", r"renseanlæg", r"overløb", r"\bafløb", r"afledning", r"septiktank",
        r"nedsivningsanlæg", r"samletank", r"tilslutning\s+til\s+(?:offentlig\s+)?kloak", r"minirenseanlæg", r"rodzone",
    )),
    EmneDef("regnvandsbassin", "aktivitet", (r"regnvand", r"overfladevand", r"nedsivning", r"regnbed", r"vejvand", r"tagvand", r"regnbassin", r"\bLAR\b")),
    EmneDef("jordforurening", "aktivitet", (
        r"jordforurening", r"forurenet\s+(?:jord|grund|areal|ejendom)", r"forurenede\s+(?:jord|grund|areal)", r"kortlægning", r"kortlagt", r"jordflytning",
        r"\bPFAS", r"olieforurening", r"forureningsundersøgelse", r"oprensning(?!smateriale)", r"\bV1\b|\bV2\b", r"losseplads", r"lossepladsen",
    )),
    EmneDef("affald", "aktivitet", (
        r"affald", r"genbrugsplads", r"deponi", r"forbrændingsanlæg", r"skrot", r"autoophug", r"ophugning", r"kompost", r"bioaffald",
        r"genanvend", r"modtagelse\s+af\s+jord", r"jordmodtage", r"nedknusning", r"nedbrydning\s+af", r"slagge", r"flyveaske", r"restprodukt",
    )),
    EmneDef("støj", "aktivitet", (r"støj", r"vibration", r"lavfrekvent", r"beflyvning", r"flystøj", r"trafikstøj")),
    EmneDef("lugt", "aktivitet", (r"\blugt", r"odeur", r"stank", r"lugtgene")),
    EmneDef("luft/røg/støv", "aktivitet", (r"\brøg", r"skorsten", r"brændeovn", r"støvgene", r"\bstøv\b", r"luftforurening", r"partikel", r"emission", r"røggas", r"fyringsanlæg", r"forbrænding", r"afbrænding")),
    EmneDef("grundvand/BNBO/pesticider", "aktivitet", (
        r"grundvand", r"\bBNBO", r"boringsnær", r"pesticid", r"vandforsyning", r"drikkevand", r"indvindingsopland", r"\bOSD\b",
        r"vandindvinding", r"vindindvinding", r"vandværk", r"indvindingstilladelse", r"kildeplads", r"indsatsplan", r"sprøjte",
    )),
    EmneDef("boring/brønd", "aktivitet", (r"\bboring(?!snær)", r"\bbrønd", r"jordvarme", r"geotermi", r"erdvarme", r"varmepumpe", r"prøvepumpning", r"horisontalt\s+filter")),
    EmneDef("råstofindvinding", "aktivitet", (r"råstof", r"grusgrav", r"sandgrav", r"kalkbrud", r"\bgrus\b", r"lergrav", r"tørvegrav", r"indvinding\s+af\s+(?:sand|grus|ler|kalk|sten)", r"stenbrud", r"\bgrav\b", r"efterbehandling\s+af\s+(?:grav|råstof)")),
    EmneDef("vejanlæg", "aktivitet", (
        r"vejanlæg", r"motorvej", r"omfartsvej", r"vejprojekt", r"cykelsti", r"\bvejen\b", r"\bvej\b", r"jernbane", r"letbane",
        r"banestrækning", r"banelegeme", r"\bbro\b", r"tunnel", r"lufthavn", r"flyveplads", r"landingsbane", r"parkeringsplads",
        r"vejdirektorat", r"anlægsloven",
    )),
    EmneDef("havn/kyst", "aktivitet", (
        r"\bhavn", r"kystbeskyt", r"kystdirektorat", r"\bkyst", r"marina", r"sejlrende", r"færgeleje", r"\bmoler?\b", r"bådebro",
        r"badebro", r"kystsikring", r"strandbeskyttelse", r"høfde", r"\bmole\b", r"sandfodring", r"landindvinding", r"\bkaj\b",
    )),
    EmneDef("lokalplan/kommuneplan", "aktivitet", (
        r"lokalplan", r"kommuneplan", r"planlov", r"byplan", r"planforslag", r"plantillæg", r"regionplan", r"byudvikling",
        r"zonetilladelse", r"landzone", r"byzone", r"planer\s+og\s+programmer", r"\bplan\b(?=forslag)", r"planlægning", r"bebyggelsesplan",
        r"kommuneplantillæg", r"rammer\s+for\s+lokalplan", r"detailhandel", r"\bboligområde", r"\bboliger\b",
    )),
    EmneDef("industri/virksomhed (listevirksomhed)", "aktivitet", (
        r"virksomhed", r"industri", r"fabrik", r"værksted", r"renseri", r"bageri", r"slagteri", r"asfaltværk", r"betonværk",
        r"kraftvarmeværk", r"\bværk\b", r"produktionsanlæg", r"\bproduktion\b", r"listevirksomhed", r"\bA/S\b", r"\bApS\b",
        r"maskinfabrik", r"jernstøberi", r"galvanisering", r"lakering", r"autolakering", r"auto\w*værksted", r"stålværk", r"raffinaderi",
        r"destruktionsanlæg", r"gartneri", r"\bstål\b", r"skibsværft", r"\bværft\b", r"cementfabrik", r"savværk", r"tørreri", r"mejeri", r"kraftværk",
    )),
    EmneDef("skydebane/motorsport", "aktivitet", (r"skydebane", r"motorsport", r"motocross", r"gokart", r"crossbane", r"skydeklub", r"skydning", r"skyttefore", r"motorbane", r"\bsvæveflyve")),
    EmneDef("sports-/fritidsanlæg", "aktivitet", (
        r"kunstgræs", r"idrætsanlæg", r"sportsanlæg", r"fodboldbane", r"\bgolf", r"ridebane", r"rideskole", r"hestesport", r"campingplads",
        r"svømmehal", r"fritidsanlæg", r"festival", r"spejder", r"kolonihave", r"idrætshal", r"sportshal", r"forlystelse", r"fritidsfiskeri",
    )),
    EmneDef("tankanlæg/olie", "aktivitet", (r"tankanlæg", r"olietank", r"\btank\b", r"\bolie", r"benzin", r"brændstof", r"tankstation", r"fyringsolie", r"dieselolie", r"\bdiesel\b", r"ilandføring")),
    EmneDef("slam", "aktivitet", (r"\bslam", r"slamanlæg", r"spildevandsslam", r"slamlagun", r"biomasse")),
    EmneDef("kemikalier", "aktivitet", (r"kemikali", r"kemisk\s+stof", r"opløsningsmid", r"biocid", r"farlige\s+stoffer", r"\bklor\b", r"rensemiddel", r"risikobekendtgørelse", r"\bseveso", r"kvik?sølv", r"lakeringsanlæg", r"galvano")),
    EmneDef("natur/Natura 2000", "aktivitet", (
        r"Natura\s*2000", r"habitat", r"fuglebeskyttelse", r"§\s*3[-\s]?område", r"beskyttet\s+(?:natur|sø|mose|eng|hede|overdrev)", r"naturbeskyt",
        r"bilag\s*IV", r"kvælstofdeposition", r"tålegrænse", r"naturtype", r"\bramsar", r"\bnatur(?![-\w])", r"\bfredet\b", r"arter\s+på\s+bilag",
        r"skovrejsning", r"\bskov(?:e|en|bryn)?\b", r"skovbyggelinje", r"strandbeskyttelseslinje", r"søbeskyttelseslinje", r"åbeskyttelseslinje", r"fuglebeskyttelsesområde",
    )),
    EmneDef("fredning", "aktivitet", (r"fredning", r"fredningsforslag", r"fredningsnævn", r"fredede?\b", r"fredningsbestemmelser", r"fredningskendelse")),
    EmneDef("vandløb/søer", "aktivitet", (r"vandløb", r"vandløbs", r"\bsøer?\b", r"\bbæk\b", r"vandstand", r"\bådal", r"dræn\b", r"oversvømm", r"opstemning", r"fiskepas", r"regulering\s+af\s+vandløb")),
    EmneDef("akvakultur", "aktivitet", (r"dambrug", r"havbrug", r"akvakultur", r"fiskeopdræt", r"fiskeri", r"muslinge", r"fiskefarm", r"fiskeopdræt", r"recirkuleringsanlæg", r"ørred")),
    EmneDef("vandområdeplan/miljømål", "aktivitet", (
        r"vandområdeplan", r"indsatsprogram", r"\bvandplan(?:en|er|erne)?\b", r"miljømålsloven", r"vandplanlægningsloven",
        r"forringelsesforbud", r"forringelse\s+af\s+(?:\w+\s+)?(?:tilstand|økologisk)", r"\bWeser", r"god\s+(?:økologisk|kemisk)\s+tilstand",
        r"miljøkvalitetskrav",
    )),
    EmneDef("energianlæg", "aktivitet", (
        r"varmeværk", r"kraftvarme", r"fjernvarme", r"energianlæg", r"elnet", r"højspænding", r"transformerstation", r"\bkabel", r"gasledning", r"\bbrint",
        r"\bPtX", r"\bCCS\b", r"CO2[-\s]?fangst", r"energiprojekt", r"\bbiomasse", r"transmissionsanlæg", r"elforsyning", r"\bgasanlæg", r"ledningsanlæg",
        r"\bgas\b", r"varmeproduktion", r"energiø", r"havvindmøllepark", r"elektricitetsforsyning",
    )),
)

EMNER_BY_NAVN: dict[str, EmneDef] = {e.navn: e for e in EMNER}


def compile_emner() -> list[tuple[EmneDef, list[re.Pattern[str]]]]:
    return [(e, [re.compile(p, re.IGNORECASE) for p in e.moenstre]) for e in EMNER]
