"""Pydantic-modeller for LLM-outputtet (structured outputs).

Skemaerne er holdt inden for hvad `output_config.format` understøtter: kun objekter med `additionalProperties:
false`, lister, strenge, bool, Literal-enums og `str | None`. Ingen min/max-længder. Alle felter er påkrævede (ingen
defaults), så modellen altid udfylder dem; tomme lister/`null` bruges for "intet".
"""
from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict

KlagerType = Literal["nabo", "forening", "virksomhed", "ansoeger", "myndighed", "borger", "ukendt"]
SpoergsmaalType = Literal["materiel_fortolkning", "skoen", "proces", "formalitet", "bevis_oplysning", "eu_ret"]
Vaegt = Literal["central", "supplerende"]
Styrke = Literal["fast_praksis", "begyndende", "enkeltstaaende", "uklar_modstridende"]
Aktualitet = Literal["gaeldende", "usikker", "forladt"]


class _Base(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Retsspoergsmaal(_Base):
    spoergsmaal: str
    svar: str
    type: SpoergsmaalType
    bestemmelser: list[str]
    praksisudsagn: str
    afgoerende_fakta: list[str]
    citat: str
    vaegt: Vaegt
    henviser_til: list[str]


class Praksisaendring(_Base):
    aendres: bool
    begrundelse: str | None


class Afgoerelsesanalyse(_Base):
    resume: str
    udfald: str
    projekttype: str
    klagertyper: list[KlagerType]
    retsspoergsmaal: list[Retsspoergsmaal]
    praksisaendring: Praksisaendring


class Praksislinje(_Base):
    titel: str
    gaeldende_praksis: str
    udvikling: str | None
    styrke: Styrke
    aktualitet: Aktualitet
    aktualitet_begrundelse: str | None
    ledende: list[str]
    stoettende: list[str]
    afvigende: list[str]


class Praksislinjer(_Base):
    linjer: list[Praksislinje]


class KlagertypeSvar(_Base):
    klagertyper: list[KlagerType]


def json_schema(model: type[BaseModel]) -> dict[str, Any]:
    """Skema til `output_config.format` (SDK'ens transform_schema fjerner/omskriver uunderstøttede dele)."""
    from anthropic import transform_schema

    return transform_schema(model)


def output_format(model: type[BaseModel]) -> dict[str, Any]:
    return {"type": "json_schema", "schema": json_schema(model)}
