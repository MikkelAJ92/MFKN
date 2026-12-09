"""Datakontrakt mellem extract- og load-trinnet (se docs/DESIGN.md §5).

Dette modul er den ENESTE fælles grænseflade mellem udtræk og graf-loader.
Ændringer her skal afspejles i både `extract/*` og `graph/*`.

Konventioner:
- Datoer er ISO-strenge ("YYYY-MM-DD") eller None.
- Nøgler (`key`) er normaliserede, lowercase-strenge og stabile på tværs af kørsler.
- Lister må være tomme; ukendte skalarværdier er None.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Literal

from .config import METODE, SCHEMA_VERSION

RetsaktType = Literal["lov", "bekendtgoerelse", "direktiv", "forordning", "konvention", "andet"]
UdgaveType = Literal["LBK", "LOV", "BEK", "DIR", "FORORDNING", "CIR", "VEJ", "andet"]
MyndighedType = Literal[
    "kommune", "styrelse", "direktorat", "region", "amt", "fredningsnaevn", "ministerium", "andet"
]
OmraadeType = Literal["natura2000", "habitatomraade", "fuglebeskyttelsesomraade", "ramsar", "vandomraade"]


@dataclass
class Lovomraade:
    id: str
    navn: str


@dataclass
class AfgoerelseInfo:
    id: str
    titel: str
    dato: str | None
    publiceret: str | None
    jnr: list[str]
    url: str
    udsteder: str | None  # API-feltet "authority", fx "Naturklagenævnet"
    lovomraader: list[Lovomraade]
    resume: str
    tekst: str  # ren tekst (HTML fjernet), afsnit adskilt af "\n\n"
    er_naevnsafgoerelse: bool | None
    indbragt_for_domstol: bool | None
    er_principafgoerelse: bool | None
    klagegebyr_tilbagebetales: bool | None = None
    afgjort_af: Literal["formanden", "naevnet"] | None = None
    udsteder_kode: str | None = None  # normaliseret nævnskode: "MFKN", "NMKN", "NKN", "MKN", ...
    har_bilag: bool = False  # True hvis API-objektet har vedhæftede dokumenter/bilag


@dataclass
class HjemmelRef:
    """Én bestemmelse fra indledningen 'har truffet afgørelse efter …'."""
    retsakt_key: str
    paragraf: str  # normaliseret, fx "24 a"
    stk: str | None
    nr: str | None
    raw: str


@dataclass
class BestemmelseRef:
    """Aggregeret henvisning til én paragraf (alle forekomster i teksten)."""
    retsakt_key: str
    paragraf: str
    stk: list[str]
    antal: int
    uddrag: str  # første forekomst, ≤300 tegn


@dataclass
class RetsaktRef:
    key: str  # fx "miljøbeskyttelsesloven", "habitatdirektivet"
    navn: str
    type: RetsaktType
    antal: int


@dataclass
class UdgaveRef:
    """Konkret udgave af en retsakt fra fodnoter, fx 'Bekendtgørelse nr. 516 af 23. april 2020 om …'."""
    key: str  # f"{type}-{nummer}-{år}", fx "BEK-516-2020"; EU: "DIR-2011/92/EU"
    type: UdgaveType
    nummer: str | None
    dato: str | None
    titel: str | None
    retsakt_key: str | None  # abstrakt retsakt hvis titlen kan mappes
    fodnote: int | None


@dataclass
class MyndighedRef:
    key: str  # lowercase normaliseret navn, fx "frederikssund kommune", "miljøstyrelsen"
    navn: str  # pæn form, fx "Frederikssund Kommune"
    type: MyndighedType


@dataclass
class PaaklagetRef:
    myndighed: MyndighedRef
    dato: str | None  # dato for den påklagede afgørelse
    emne: str | None  # tekst efter "om …" (≤300 tegn)


@dataclass
class UdfaldRef:
    navn: str  # kontrolleret vokabular, se extract/vocab.py UDFALD
    raw: str


@dataclass
class EmneRef:
    navn: str  # kontrolleret taksonomi, se extract/vocab.py EMNER
    kilde: Literal["titel", "tekst"]


@dataclass
class DomRef:
    key: str  # "EU:C-461/13", "UFR:U.2015.123H", eller "DK:<domstol>:<dato>:<sagsnr>"
    domstol: str  # "EU-Domstolen", "Højesteret", "Østre Landsret", "Vestre Landsret", "byret", "ukendt"
    sagsnr: str | None
    dato: str | None
    navn: str | None
    ufr: str | None
    praemis: str | None
    uddrag: str


@dataclass
class AfgoerelseRef:
    """Henvisning til en anden nævnsafgørelse (løses mod korpus i load-trinnet via jnr)."""
    key: str  # "jnr:<jnr>" hvis jnr kendt, ellers "ref:<udsteder>:<dato>"
    jnr: str | None
    dato: str | None
    udsteder: str | None  # "MFKN", "NMKN", "NKN", "MKN", ...
    raw: str
    uddrag: str


@dataclass
class OmraadeRef:
    key: str  # f"{type}:{nr}", fx "natura2000:162", "habitatomraade:H143", "vandomraade:206"
    type: OmraadeType
    nr: str
    navn: str | None
    uddrag: str
    del_af: list[str] = field(default_factory=list)  # overordnede områdenøgler, fx ["natura2000:162"]


@dataclass
class Extraction:
    afgoerelse: AfgoerelseInfo
    hjemmel: list[HjemmelRef] = field(default_factory=list)
    bestemmelser: list[BestemmelseRef] = field(default_factory=list)
    retsakter: list[RetsaktRef] = field(default_factory=list)
    udgaver: list[UdgaveRef] = field(default_factory=list)
    paaklagede: list[PaaklagetRef] = field(default_factory=list)
    udfald: list[UdfaldRef] = field(default_factory=list)
    emner: list[EmneRef] = field(default_factory=list)
    domme: list[DomRef] = field(default_factory=list)
    afgoerelsesreferencer: list[AfgoerelseRef] = field(default_factory=list)
    omraader: list[OmraadeRef] = field(default_factory=list)
    kommuner: list[str] = field(default_factory=list)  # pæn form uden "Kommune", fx "Slagelse"
    metode: str = METODE
    schema_version: int = SCHEMA_VERSION

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @staticmethod
    def from_dict(d: dict[str, Any]) -> "Extraction":
        a = dict(d["afgoerelse"])
        a["lovomraader"] = [Lovomraade(**x) for x in a.get("lovomraader", [])]
        return Extraction(
            afgoerelse=AfgoerelseInfo(**a),
            hjemmel=[HjemmelRef(**x) for x in d.get("hjemmel", [])],
            bestemmelser=[BestemmelseRef(**x) for x in d.get("bestemmelser", [])],
            retsakter=[RetsaktRef(**x) for x in d.get("retsakter", [])],
            udgaver=[UdgaveRef(**x) for x in d.get("udgaver", [])],
            paaklagede=[
                PaaklagetRef(myndighed=MyndighedRef(**x["myndighed"]), dato=x.get("dato"), emne=x.get("emne"))
                for x in d.get("paaklagede", [])
            ],
            udfald=[UdfaldRef(**x) for x in d.get("udfald", [])],
            emner=[EmneRef(**x) for x in d.get("emner", [])],
            domme=[DomRef(**x) for x in d.get("domme", [])],
            afgoerelsesreferencer=[AfgoerelseRef(**x) for x in d.get("afgoerelsesreferencer", [])],
            omraader=[OmraadeRef(**x) for x in d.get("omraader", [])],
            kommuner=list(d.get("kommuner", [])),
            metode=d.get("metode", METODE),
            schema_version=d.get("schema_version", SCHEMA_VERSION),
        )


def bestemmelse_key(retsakt_key: str, paragraf: str) -> str:
    """Nøgle for en Bestemmelse-node, fx 'miljøbeskyttelsesloven § 24 a'.

    EU-artikler, bilag og kapitler bruger hhv. 'art. 6', 'bilag 6' og 'kap. 5'
    → 'habitatdirektivet art. 6', 'miljøvurderingsloven bilag 6', 'miljøbeskyttelsesloven kap. 5'.
    """
    if paragraf.startswith(("art.", "bilag ", "kap. ")):
        return f"{retsakt_key} {paragraf}"
    return f"{retsakt_key} § {paragraf}"
