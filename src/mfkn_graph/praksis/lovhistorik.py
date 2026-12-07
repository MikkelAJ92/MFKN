"""Lovhistorik: lovfamilier og lovskift, så praksis kan følges på tværs af lovreformer (PRAKSIS_DESIGN §2a).

Tre ting:

1. `dagaeldende(key, dato)`: en bestemmelse, der er normaliseret til en *nuværende* lov, men som i en afgørelse fra før
   lovens ikrafttræden må have hørt til en *anden* lov med samme kaldenavn, omdøbes til en key for den dagældende lov.
   Eksempel: "miljøvurderingsloven § 3" i en afgørelse fra 2012 er lov om miljøvurdering af planer og programmer
   (2004), ikke § 3 i miljøvurderingsloven af 2016. Den nye key findes ikke i grafen og kobles derfor ikke forkert.
2. `familie_for(key)`: bestemmelser, der regulerer det samme på tværs af reformer, får samme lovfamilie. Trin 2
   grupperer efter familie (og klyngedeler semantisk) i stedet for efter paragrafnummer, så det samme retsspørgsmål
   under VVM-bekendtgørelsen, planloven og miljøvurderingsloven havner i samme praksislinje.
3. `lovskift(familie)` / `lovskift_efter(familie, dato)`: datoer for væsentlige lovskift i familien, til trin 2's input
   og til markering af praksislinjer, der ikke er bekræftet efter et lovskift.

UDKAST: tabellen er skrevet ud fra generel viden og skal verificeres af en fagperson (`verificeret: False`).
Ret datoer/afgrænsning her; ændringer slår igennem i trin 2's gruppering og input (input-hash) ved næste kørsel.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class Lovskift:
    dato: str  # ÅÅÅÅ-MM-DD (ikrafttræden)
    tekst: str
    verificeret: bool = False


@dataclass(frozen=True)
class Familie:
    key: str
    navn: str
    retsakter: frozenset[str]  # Retsakt.key – hele retsakten hører til familien
    bestemmelser: frozenset[str] = frozenset()  # enkelte Bestemmelse.key i andre retsakter (fx planlovens VVM-regler)
    skift: tuple[Lovskift, ...] = field(default_factory=tuple)


FAMILIER: tuple[Familie, ...] = (
    Familie(
        key="miljoevurdering",
        navn="Miljøvurdering (VVM og planer/programmer)",
        retsakter=frozenset({"miljøvurderingsloven", "vvm-bekendtgørelsen", "miljøvurderingsbekendtgørelsen",
                             "vvm-direktivet", "smv-direktivet", "smv-loven-2004"}),
        bestemmelser=frozenset({"planloven § 11 g"}),
        skift=(
            Lovskift("2004-07-21", "Lov om miljøvurdering af planer og programmer (lov nr. 316 af 31. maj 2004) "
                                   "træder i kraft (gennemfører SMV-direktivet)."),
            Lovskift("2017-05-16", "Miljøvurderingsloven (lov nr. 425 af 18. maj 2016) træder i kraft og afløser "
                                   "VVM-reglerne i planloven/VVM-bekendtgørelsen og lov om miljøvurdering af planer "
                                   "og programmer; paragrafnumre ændres."),
        ),
    ),
    Familie(
        key="klagenaevn",
        navn="Klagenævnets organisation, kompetence og prøvelse",
        retsakter=frozenset({"nmkn-loven", "mfkn-loven"}),
        skift=(
            Lovskift("2011-01-01", "Natur- og Miljøklagenævnet afløser Naturklagenævnet og Miljøklagenævnet."),
            Lovskift("2017-02-01", "Miljø- og Fødevareklagenævnet (lov nr. 1715 af 27. december 2016) afløser "
                                   "Natur- og Miljøklagenævnet."),
        ),
    ),
    Familie(
        key="husdyrbrug",
        navn="Husdyrbrug",
        retsakter=frozenset({"husdyrbrugloven"}),
        skift=(
            Lovskift("2007-01-01", "Husdyrbrugloven træder i kraft; godkendelse af husdyrbrug flyttes fra "
                                   "miljøbeskyttelsesloven/VVM til husdyrbrugloven."),
            Lovskift("2017-08-01", "Ny husdyrregulering (arealbaseret/emissionsbaseret) træder i kraft."),
        ),
    ),
)

# Kaldenavne, der har skiftet betydning: (Retsakt.key, gælder fra, key for den dagældende lov før datoen)
_DAGAELDENDE: tuple[tuple[str, str, str], ...] = (
    ("miljøvurderingsloven", "2017-05-16", "smv-loven-2004"),
)

_RETSAKT_FAMILIE = {r: f for f in FAMILIER for r in f.retsakter}
_BESTEMMELSE_FAMILIE = {b: f for f in FAMILIER for b in f.bestemmelser}
_FAMILIE = {f.key: f for f in FAMILIER}


def _retsakt(key: str) -> str:
    """'miljøbeskyttelsesloven § 33, stk. 1' -> 'miljøbeskyttelsesloven'; 'vvm-direktivet art. 4' -> 'vvm-direktivet'."""
    for sep in (" § ", " art. ", " bilag "):
        if sep in key:
            return key.split(sep, 1)[0]
    return key


def _dato(d: Any) -> str | None:
    s = str(d or "")[:10]
    return s if len(s) == 10 and s[4] == "-" else None


DAGAELDENDE_PREFIX = "dagældende "


def dagaeldende(key: str | None, dato: Any, raa: str | None = None) -> str | None:
    """Key for den lov, der faktisk gjaldt (uændret, hvis intet kaldenavn har skiftet).

    Skriver afgørelsen selv "dagældende" (`raa`, bestemmelsen som modellen skrev den), vejer det tungere end datoen:
    kendte kaldenavne omdøbes, andre får præfikset "dagældende ", så de ikke kobles til den nuværende lovs paragraffer.
    """
    if not key:
        return key
    r = _retsakt(key)
    if raa and "dagældende" in raa.lower():
        for navn, _fra, gammel in _DAGAELDENDE:
            if r == navn:
                return gammel + key[len(r):]
        return key if key.startswith(DAGAELDENDE_PREFIX) else DAGAELDENDE_PREFIX + key
    d = _dato(dato)
    if d is None:
        return key
    for navn, fra, gammel in _DAGAELDENDE:
        if r == navn and d < fra:
            return gammel + key[len(r):]
    return key


def tidsret_bestemmelser(bestemmelser: list[dict[str, Any]], dato: Any) -> list[dict[str, Any]]:
    """Kopi af verifikationens bestemmelser med `key` rettet til den dagældende lov (og `dagaeldende: True`)."""
    ud = []
    for b in bestemmelser:
        b = dict(b)
        ny = dagaeldende(b.get("key"), dato, b.get("raw"))
        if ny != b.get("key"):
            b.update(key=ny, dagaeldende=True, i_graf=False)
        ud.append(b)
    return ud


def familie_for(key: str | None) -> Familie | None:
    if not key:
        return None
    key = key.removeprefix(DAGAELDENDE_PREFIX)
    if key in _BESTEMMELSE_FAMILIE:
        return _BESTEMMELSE_FAMILIE[key]
    for b, f in _BESTEMMELSE_FAMILIE.items():  # 'planloven § 11 g, stk. 2' hører under 'planloven § 11 g'
        if key.startswith(b + ",") or key.startswith(b + " stk"):
            return f
    return _RETSAKT_FAMILIE.get(_retsakt(key))


def familie(key: str) -> Familie | None:
    return _FAMILIE.get(key)


def lovskift(familie_key: str | None) -> tuple[Lovskift, ...]:
    f = _FAMILIE.get(familie_key or "")
    return f.skift if f else ()


def lovskift_efter(familie_key: str | None, dato: Any) -> list[Lovskift]:
    """Lovskift i familien efter `dato` (alle, hvis dato mangler)."""
    d = _dato(dato)
    return [s for s in lovskift(familie_key) if d is None or s.dato > d]
