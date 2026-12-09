"""Test MCP-serveren end-to-end: start `mfkn_graph.mcp_server` som subprocess og tal MCP over stdio.

Listning af værktøjer kræver ikke Neo4j; kald der rammer databasen kræver `MFKN_TEST_GRAPH=1` (read-only).
"""
from __future__ import annotations

import asyncio
import json
import os
import sys

import pytest

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

GRAF = pytest.mark.skipif(os.environ.get("MFKN_TEST_GRAPH") != "1",
                          reason="Sæt MFKN_TEST_GRAPH=1 for tests mod den fulde Neo4j-graf (read-only)")

FORVENTEDE = {"soeg_afgoerelser", "lignende_sager", "hent_afgoerelse", "praksis_for_bestemmelse",
              "relaterede_afgoerelser", "praksis_for_omraade", "statistik", "vokabular", "citerede_domme",
              "praksislinjer", "hent_praksislinje", "soeg_retsspoergsmaal", "principielle_afgoerelser",
              "om_datagrundlag"}


def _params(**env) -> StdioServerParameters:
    e = {k: v for k, v in os.environ.items() if k.startswith(("NEO4J_", "PATH", "HOME", "LANG", "LC_"))}
    e.update(env)
    return StdioServerParameters(command=sys.executable, args=["-m", "mfkn_graph.mcp_server"], env=e)


def _run(coro_fn, **env):
    async def main():
        async with stdio_client(_params(**env)) as (r, w):
            async with ClientSession(r, w) as s:
                init = await s.initialize()
                return await coro_fn(s, init)

    return asyncio.run(asyncio.wait_for(main(), timeout=90))


def _tekst(res) -> str:
    assert res.content, "tomt svar"
    return res.content[0].text


def test_server_info_og_instructions():
    async def f(s, init):
        return init

    init = _run(f)
    assert init.server_info.name == "mfkn-praksis"
    ins = init.instructions
    for ord_ in ("jnr", "url", "vokabular", "naevnets_vurdering", "kontrol", "fra_tegn", "om_datagrundlag",
                 "praksislinjer"):
        assert ord_ in ins


def test_list_tools_alle_med_beskrivelser():
    async def f(s, init):
        return (await s.list_tools()).tools

    tools = {t.name: t for t in _run(f)}
    assert set(tools) == FORVENTEDE
    for navn, t in tools.items():
        assert t.description and len(t.description) > 150, navn
        assert t.input_schema["type"] == "object"
        assert t.annotations and t.annotations.read_only_hint is True, navn
    # påkrævede parametre og typer
    assert tools["praksis_for_bestemmelse"].input_schema["required"] == ["bestemmelse"]
    assert tools["statistik"].input_schema["required"] == ["dimension"]
    assert tools["lignende_sager"].input_schema["required"] == ["beskrivelse"]
    props = tools["soeg_afgoerelser"].input_schema["properties"]
    assert {"tekst", "lovomraade", "emne", "udfald", "myndighed", "kommune", "fra_dato", "til_dato", "limit"} <= set(props)
    assert "kun_naevnets_vurdering" in tools["lignende_sager"].input_schema["properties"]
    assert {"id", "jnr", "med_tekst", "afsnit", "fra_tegn", "analyse"} <= set(tools["hent_afgoerelse"].input_schema["properties"])
    assert "kun_kontrollerede" in tools["praksislinjer"].input_schema["properties"]
    assert tools["om_datagrundlag"].input_schema.get("required") in (None, [])


def test_brugerfejl_giver_besked_uden_database():
    """Ukendt dimension afvises før databasen røres — svaret er en forklaring, ikke en fejl."""
    async def f(s, init):
        return await s.call_tool("statistik", {"dimension": "farve"})

    res = _run(f)
    assert not res.is_error
    d = json.loads(_tekst(res))
    assert d["resultater"] == [] and "Gyldige" in d["bemaerkning"]


def test_neo4j_nede_giver_dansk_fejl():
    async def f(s, init):
        return await s.call_tool("vokabular", {"type": "udfald"})

    res = _run(f, NEO4J_URI="bolt://127.0.0.1:1")
    d = json.loads(_tekst(res))
    assert "Kan ikke forbinde til Neo4j på bolt://127.0.0.1:1" in d["fejl"] and "startet" in d["fejl"]


@GRAF
def test_kald_soeg_og_hent():
    async def f(s, init):
        a = await s.call_tool("soeg_afgoerelser", {"tekst": "klapning", "lovomraade": "havmiljø", "limit": 3})
        b = await s.call_tool("hent_afgoerelse", {"jnr": "23/04985", "afsnit": "naevnets_vurdering", "max_tegn": 2000})
        return a, b

    a, b = _run(f)
    assert not a.is_error and not b.is_error
    da, db_ = json.loads(_tekst(a)), json.loads(_tekst(b))
    assert da["antal_i_alt"] >= 10 and len(da["resultater"]) == 3
    assert da["resultater"][0]["url"].startswith("https://mfkn.naevneneshus.dk/afgoerelse/")
    assert db_["jnr"] == "23/04985" and db_["afsnit"][0]["sektionstype"] == "naevnets_vurdering"
    assert "\n  " not in _tekst(a)  # kompakt JSON uden indrykning


@GRAF
def test_kald_bestemmelse_og_statistik_og_domme():
    async def f(s, init):
        return [
            await s.call_tool("praksis_for_bestemmelse", {"bestemmelse": "mbl § 24 a", "limit": 3}),
            await s.call_tool("statistik", {"dimension": "myndighedstype"}),
            await s.call_tool("citerede_domme", {"dom": "C-461/13", "limit": 2}),
            await s.call_tool("praksis_for_omraade", {"omraade": "Natura 2000 nr. 162", "limit": 2}),
            await s.call_tool("relaterede_afgoerelser", {"jnr": "18/05071", "limit": 2}),
            await s.call_tool("vokabular", {"type": "emner"}),
        ]

    best, stat, dom, omr, rel, voc = [json.loads(_tekst(r)) for r in _run(f)]
    assert best["bestemmelse"] == "miljøbeskyttelsesloven § 24 a" and best["antal_afgoerelser"] > 50
    assert any(x["vaerdi"] == "kommune" for x in stat["resultater"])
    assert dom["domme"][0]["navn"] == "Weser" and len(dom["resultater"]) == 2
    assert omr["omraader"][0]["nr"] == "162"
    assert rel["udgangspunkt"]["jnr"] == "18/05071"
    assert any(x["navn"] == "støj" for x in voc["resultater"])
