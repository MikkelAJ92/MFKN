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

Datoer og lovnumre er kontrolleret mod retsinformation.dk (december 2026; `verificeret`, `kilde`). Ændringer i
FAMILIER slår igennem i trin 2's gruppering og input (input-hash), så berørte grupper genkøres ved næste
`praksislinjer --resume`. RETSAKT_SKIFT bruges kun til markering (lovskift_efter, aktualitet_advarsler).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class Lovskift:
    dato: str  # ÅÅÅÅ-MM-DD (ikrafttræden)
    tekst: str
    verificeret: bool = False
    kilde: str = ""  # retsinformation.dk/eli/... (ELI for loven eller lovbekendtgørelsen med ikrafttrædelsesnoten)


@dataclass(frozen=True)
class Familie:
    key: str
    navn: str
    retsakter: frozenset[str]  # Retsakt.key – hele retsakten hører til familien
    bestemmelser: frozenset[str] = frozenset()  # enkelte Bestemmelse.key i andre retsakter (fx planlovens VVM-regler)
    skift: tuple[Lovskift, ...] = field(default_factory=tuple)


_RI = "https://www.retsinformation.dk/eli/lta/"


def _v(dato: str, tekst: str, kilde: str) -> Lovskift:
    """Lovskift, der er kontrolleret mod lovteksten/ikrafttrædelsesnoten på retsinformation.dk."""
    return Lovskift(dato, tekst, True, _RI + kilde)


_KOMMUNALREFORM = "Kommunalreformen"

FAMILIER: tuple[Familie, ...] = (
    Familie(
        key="miljoevurdering",
        navn="Miljøvurdering (VVM og planer/programmer)",
        retsakter=frozenset({"miljøvurderingsloven", "vvm-bekendtgørelsen", "miljøvurderingsbekendtgørelsen",
                             "vvm-direktivet", "smv-direktivet", "smv-loven-2004"}),
        bestemmelser=frozenset({"planloven § 11 g", "planloven § 11 h", "planloven § 11 i"}),
        skift=(
            _v("2004-07-21", "Lov om miljøvurdering af planer og programmer (lov nr. 316 af 5. maj 2004) træder i "
                             "kraft (gennemfører SMV-direktivet 2001/42/EF).", "2004/316"),
            _v("2007-01-01", f"{_KOMMUNALREFORM} (lov nr. 571 af 24. juni 2005): VVM flyttes fra amternes "
                             "regionplanlægning (planlovens § 6 c m.fl.) til kommunerne og planlovens §§ 11 g-11 i.",
               "2007/813"),
            _v("2009-04-15", "Lov nr. 250 af 31. marts 2009 udvider lov om miljøvurdering af planer og programmer.",
               "2015/1533"),
            _v("2017-05-16", "Miljøvurderingsloven (lov nr. 425 af 18. maj 2016) træder i kraft (gennemfører "
                             "direktiv 2014/52/EU) og afløser planlovens §§ 11 g-11 i/VVM-bekendtgørelsen, "
                             "VVM-reglerne i sektorlove (bl.a. råstofloven og VE-loven) og lov om miljøvurdering af "
                             "planer og programmer; paragrafnumre ændres. VVM for husdyrbrug ligger herefter i "
                             "husdyrbrugloven. De gamle regler gælder fortsat for klager over 1. instans-afgørelser "
                             "truffet før 16. maj 2017 (§ 57).", "2016/425"),
            _v("2021-01-01", "Lov nr. 2192 af 29. december 2020 ændrer miljøvurderingsloven (bl.a. §§ 4, 15, 17-28) "
                             "og husdyrbrugloven for at gennemføre VVM-direktivet korrekt.", "2020/2192"),
            _v("2025-07-01", "Lov nr. 560 af 27. maj 2025: loven hedder herefter \"lov om miljøvurderinger\" og "
                             "omfatter også planlagte aktiviteter i havområder uden for national jurisdiktion.",
               "2025/560"),
        ),
    ),
    Familie(
        key="klagenaevn",
        navn="Klagenævnets organisation, kompetence og prøvelse",
        retsakter=frozenset({"nmkn-loven", "mfkn-loven"}),
        skift=(
            _v("2007-01-01", f"{_KOMMUNALREFORM}: lov nr. 571 af 9. juni 2006 ændrer klagenævn og klageadgang i en "
                             "række miljølove.", "2006/571"),
            _v("2011-01-01", "Natur- og Miljøklagenævnet (lov nr. 483 af 11. maj 2010) afløser Naturklagenævnet og "
                             "Miljøklagenævnet.", "2010/483"),
            _v("2012-08-01", "Lov nr. 580 af 18. juni 2012 reformerer klagesystemet i Natur- og Miljøklagenævnet "
                             "(bl.a. klagegebyr); gælder 1. instans-afgørelser truffet efter ikrafttræden.", "2012/580"),
            _v("2017-02-01", "Miljø- og Fødevareklagenævnet (lov nr. 1715 af 27. december 2016) afløser Natur- og "
                             "Miljøklagenævnet og Klagecenter for Fødevarer, Landbrug og Fiskeri; sager efter "
                             "planloven går til Planklagenævnet (lov nr. 1658 af 20. december 2016).", "2016/1715"),
            _v("2024-07-01", "Lov nr. 640 af 11. juni 2024: begrænset prøvelse og betydelig vægt til 1. instans ved "
                             "VE-projekter (mfkn-lovens § 11) og frister (§ 11 a); gælder ikke 1. instans-afgørelser "
                             "truffet før ikrafttræden.", "2024/640"),
        ),
    ),
    Familie(
        key="husdyrbrug",
        navn="Husdyrbrug",
        retsakter=frozenset({"husdyrbrugloven", "husdyrgodkendelsesloven"}),
        skift=(
            _v("2007-01-01", "Husdyrbrugloven (lov nr. 1572 af 20. december 2006, dengang \"husdyrgodkendelsesloven\") "
                             "træder i kraft; godkendelse af husdyrbrug flyttes fra miljøbeskyttelseslovens § 33 og "
                             "VVM-screening efter planlovens § 6 c til husdyrbrugloven.", "2009/1486"),
            _v("2011-03-15", "Lov nr. 122 af 23. februar 2011: nye regler om ammoniak, gyllebeholdere og "
                             "offentlighed; ansøgninger modtaget før behandles efter de gamle regler.", "2011/122"),
            _v("2013-01-07", "IE-direktivet gennemføres (lov nr. 446 af 23. maj 2012).", "2016/442"),
            _v("2017-05-16", "VVM-konsekvensændringer (lov nr. 427 af 18. maj 2016) træder i kraft.", "2016/442"),
            _v("2017-08-01", "Ny husdyrregulering (lov nr. 204 af 28. februar 2017): godkendelse/tilladelse efter "
                             "§§ 16 a-16 b med grænser i ammoniakemission og stipladser i stedet for dyreenheder; "
                             "§§ 10-16 ophæves, og arealer reguleres ved generelle regler.", "2017/204"),
            _v("2021-01-01", "Lov nr. 2192 af 29. december 2020 ændrer husdyrbruglovens VVM-regler.", "2020/2192"),
        ),
    ),
)

# Lovskift for retsakter uden lovfamilie. Bruges kun til markeringen af praksislinjer (lovskift_efter og
# aktualitet_advarsler), ikke til trin 2's gruppering eller input, så eksisterende praksislinjer ikke forældes.
RETSAKT_SKIFT: dict[str, tuple[Lovskift, ...]] = {
    "miljøbeskyttelsesloven": (
        _v("1992-01-01", "Miljøbeskyttelsesloven (lov nr. 358 af 6. juni 1991) træder i kraft.", "1991/358"),
        _v("2007-01-01", f"{_KOMMUNALREFORM} (lov nr. 569 af 24. juni 2005): opgaver flyttes fra amterne.",
           "2019/1218"),
        _v("2013-01-07", "IE-direktivet gennemføres (lov nr. 446 af 23. maj 2012): ny godkendelses- og "
                         "revurderingsordning for IE-virksomheder.", "2019/1218"),
    ),
    "naturbeskyttelsesloven": (
        _v("1992-07-01", "Naturbeskyttelsesloven (lov nr. 9 af 3. januar 1992) træder i kraft.", "1992/9"),
        _v("2004-10-01", "Lov nr. 454 af 9. juni 2004 (internationale naturbeskyttelsesområder, "
                         "beskyttelseslinjer m.v.).", "2022/1392"),
        _v("2007-01-01", f"{_KOMMUNALREFORM} (lov nr. 567 af 24. juni 2005).", "2022/1392"),
        _v("2008-07-01", "Lov nr. 508 af 17. juni 2008 (gennemførelse af naturbeskyttelsesdirektiver, bilag IV).",
           "2022/1392"),
        _v("2022-07-01", "Lov nr. 1057 af 30. juni 2020: forbud mod sprøjtning, gødskning og omlægning af "
                         "§ 3-arealer.", "2022/1392"),
    ),
    "planloven": (
        _v("1992-01-01", "Planloven (lov nr. 388 af 6. juni 1991) træder i kraft.", "1991/388"),
        _v("2007-01-01", f"{_KOMMUNALREFORM} (lov nr. 571 af 24. juni 2005): regionplanerne ophæves, og VVM "
                         "flyttes til §§ 11 g-11 i.", "2007/813"),
        _v("2017-02-01", "Planklagenævnet (lov nr. 1658 af 20. december 2016) overtager klager efter planloven; "
                         "Miljø- og Fødevareklagenævnet viderefører ikke praksis efter planloven.", "2016/1658"),
        _v("2017-06-15", "Modernisering af planloven (lov nr. 668 af 8. juni 2017).", "2017/668"),
    ),
    "jordforureningsloven": (
        _v("2000-01-01", "Jordforureningsloven (lov nr. 370 af 2. juni 1999) træder i kraft.", "1999/370"),
        _v("2007-01-01", "Lov nr. 507 af 7. juni 2006: ny kortlægning, regionerne overtager, jordflytning "
                         "(områdeklassificering fra 1. januar 2008).", "2017/282"),
        _v("2014-01-01", "Lov nr. 490 af 21. maj 2013: offentlig indsats over for forurening, der kan skade vand "
                         "eller natur.", "2017/282"),
    ),
    "vandløbsloven": (
        _v("1983-11-01", "Vandløbsloven (lov nr. 302 af 9. juni 1982) træder i kraft.", "1982/302"),
        _v("2007-01-01", f"{_KOMMUNALREFORM} (lov nr. 564 af 24. juni 2005).", "2019/1217"),
        _v("2011-07-15", "Lov nr. 293 af 11. april 2011 (nedklassifikation af vandløb).", "2019/1217"),
        _v("2014-01-01", "Lov nr. 1630 af 26. december 2013 (klassifikation af private og offentlige vandløb).",
           "2019/1217"),
    ),
}

# Kaldenavne, der har skiftet betydning: (Retsakt.key, gælder fra, key for den dagældende lov før datoen).
# Nævnets afgørelsesdato er kun en tilnærmelse: overgangsregler (fx miljøvurderingslovens § 57) kan lade de gamle
# regler gælde for nævnsafgørelser efter datoen. Skriver afgørelsen selv "dagældende", vejer det tungere.
_DAGAELDENDE: tuple[tuple[str, str, str], ...] = (
    ("miljøvurderingsloven", "2017-05-16", "smv-loven-2004"),
    # lov nr. 204/2017 ophævede §§ 10-16; paragraffer fra før 1. august 2017 svarer ikke til den nuværende lov
    ("husdyrbrugloven", "2017-08-01", "husdyrgodkendelsesloven"),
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


def skift_for_gruppe(typ: str | None, key: str | None) -> tuple[Lovskift, ...]:
    """Lovskift for en trin 2-gruppe: familiens skift, for en bestemmelsesgruppe retsaktens (RETSAKT_SKIFT)."""
    if typ == "familie":
        return lovskift(key)
    if typ == "bestemmelse" and key:
        return RETSAKT_SKIFT.get(_retsakt(key.removeprefix(DAGAELDENDE_PREFIX)), ())
    return ()


GAMMEL_PRAKSIS_AAR = 10


def aktualitet_advarsler(typ: str | None, key: str | None, senest: Any, idag: Any = None) -> list[str]:
    """Deterministiske advarsler om en praksislinjes aktualitet (supplerer modellens vurdering): lovskift efter
    seneste bekræftelse og praksis, der ikke er bekræftet i over GAMMEL_PRAKSIS_AAR år."""
    import datetime as _dt

    d = _dato(senest)
    if d is None:
        return []
    ud = [f"Senest bekræftet {d}, før lovskift {s.dato}: {s.tekst}"
          for s in skift_for_gruppe(typ, key) if s.dato > d]
    i = _dato(idag) or _dt.date.today().isoformat()
    if d < f"{int(i[:4]) - GAMMEL_PRAKSIS_AAR:04d}{i[4:]}":
        ud.append(f"Ikke bekræftet i over {GAMMEL_PRAKSIS_AAR} år (senest {d}).")
    return ud
