"""Tests af praksis/: skema, prompts, input, citat-verifikation, udtræk, estimat, batch-flow (fake client), trin 2,
load (Neo4j, MFKN_TEST_PRAKSIS_LOAD=1) og MCP-værktøjer uden data. Intet test kalder API'et."""
from __future__ import annotations

import dataclasses
import json
import os
import random
from types import SimpleNamespace

import pytest

from mfkn_graph import config
from mfkn_graph.praksis import inputs, llm, prompts, run, schema, verify
from mfkn_graph.praksis.inputs import AnalyseInput
from mfkn_graph.search.chunking import chunk_afgoerelse

GRAF = pytest.mark.skipif(os.environ.get("MFKN_TEST_GRAPH") != "1", reason="Sæt MFKN_TEST_GRAPH=1 (read-only mod grafen)")
LOAD = pytest.mark.skipif(os.environ.get("MFKN_TEST_PRAKSIS_LOAD") != "1",
                          reason="Sæt MFKN_TEST_PRAKSIS_LOAD=1 (skriver og rydder test-noder i Neo4j)")

KILDE = ("Miljø- og Fødevareklagenævnet har truffet afgørelse efter miljøbeskyttelsesloven § 33.\n\n"
         "Nævnet bemærker, at en nabo som udgangspunkt er klageberettiget, når vedkommende bor tæt på anlægget "
         "og er væsentligt påvirket af støj og lugt. Afstanden alene er ikke afgørende.")
CITAT = "en nabo som udgangspunkt er klageberettiget, når vedkommende bor tæt på anlægget"


def rs_dict(**kw):
    d = {"spoergsmaal": "Er en nabo klageberettiget?", "svar": "Ja", "type": "formalitet",
         "bestemmelser": ["miljøbeskyttelsesloven § 33"], "praksisudsagn": "En nabo er klageberettiget ved væsentlig påvirkning.",
         "afgoerende_fakta": ["afstand 200 m"], "citat": CITAT, "vaegt": "central", "henviser_til": ["21/01234", "C-461/13"]}
    d.update(kw)
    return d


def analyse_dict(n=1, **kw):
    d = {"resume": "Sagen drejer sig om klageberettigelse.", "udfald": "Stadfæstelse", "projekttype": "biogasanlæg", "klagertyper": ["nabo"],
         "retsspoergsmaal": [rs_dict() for _ in range(n)],
         "praksisaendring": {"aendres": False, "begrundelse": None}}
    d.update(kw)
    return d


# --------------------------------------------------------------------------- skema

class TestSkema:
    def test_valid(self):
        a = schema.Afgoerelsesanalyse.model_validate(analyse_dict())
        assert a.retsspoergsmaal[0].vaegt == "central"

    @pytest.mark.parametrize("fejl", [{"klagertyper": ["rumvæsen"]}, {"retsspoergsmaal": [rs_dict(type="andet")]},
                                      {"retsspoergsmaal": [rs_dict(vaegt="vigtig")]}, {"resume": None}])
    def test_ugyldig(self, fejl):
        with pytest.raises(Exception):
            schema.Afgoerelsesanalyse.model_validate(analyse_dict(**fejl))

    def test_ekstra_felt_afvises(self):
        with pytest.raises(Exception):
            schema.Afgoerelsesanalyse.model_validate(analyse_dict(ekstra=1))

    def test_json_schema_kompatibelt_med_structured_outputs(self):
        for m in (schema.Afgoerelsesanalyse, schema.Praksislinjer, schema.KlagertypeSvar):
            s = json.dumps(schema.json_schema(m))
            for forbudt in ("minLength", "maxLength", "minimum", "maximum", "minItems", "maxItems", "default"):
                assert forbudt not in s
            assert '"additionalProperties": false' in s

    def test_alle_felter_paakraevede(self):
        s = schema.json_schema(schema.Afgoerelsesanalyse)
        d = s["$defs"]["Retsspoergsmaal"]
        assert set(d["required"]) == set(d["properties"])

    def test_praksislinjer(self):
        schema.Praksislinjer.model_validate({"linjer": [{"titel": "t", "gaeldende_praksis": "g [a#rs1]", "udvikling": None,
                                                         "styrke": "begyndende", "aktualitet": "gaeldende", "aktualitet_begrundelse": None, "ledende": ["a#rs1"], "stoettende": [],
                                                         "afvigende": []}]})
        with pytest.raises(Exception):
            schema.Praksislinjer.model_validate({"linjer": [{"titel": "t", "gaeldende_praksis": "g", "udvikling": None,
                                                             "styrke": "stærk", "aktualitet": "gaeldende", "aktualitet_begrundelse": None, "ledende": [], "stoettende": [], "afvigende": []}]})


# --------------------------------------------------------------------------- prompts + input

def _fixture_input(sample_rulings, idx=0) -> AnalyseInput:
    r = sample_rulings[idx]
    chunks = [dataclasses.asdict(c) for c in chunk_afgoerelse(r["id"], r["body"])]
    meta = {"id": r["id"], "titel": r["title"], "dato": r["date"], "jnr": r["jnr"], "url": "https://x/" + r["id"],
            "udsteder": r["authority"], "lovomraader": ["Havmiljøloven"], "udfald": ["Ophævelse og hjemvisning"],
            "hjemmel": [{"bestemmelse": "havmiljøloven § 26", "stk": ["1"], "nr": None}], "paaklagede": [
                {"myndighed": "Søfartsstyrelsen", "dato": "2023-01-02", "emne": "klapning"}], "emner": ["klapning"],
            "tekst": "hele teksten"}
    return inputs.byg_input(meta, chunks)


class TestPromptsOgInput:
    def test_system_prompter_statiske_og_danske(self):
        for s in (prompts.SYSTEM_TRIN1, prompts.SYSTEM_TRIN2):
            assert "2026" not in s and len(s) > 1500
        assert prompts.PROMPT_VERSION
        for ord_ in ("ordret", "retsspørgsmål", "central", "formalitet", "citat", "<klagen>"):
            assert ord_ in prompts.SYSTEM_TRIN1
        blokke = prompts.system_blokke(prompts.SYSTEM_TRIN1)
        assert blokke[0]["cache_control"] == {"type": "ephemeral"}

    def test_input_fra_fixture(self, sample_rulings):
        inp = _fixture_input(sample_rulings)
        assert not inp.fuld_tekst and inp.indledning and inp.vurdering
        assert "truffet afgørelse" in inp.indledning
        # vurderingen indeholder ingen af de andre sektioner; intet afkortet; ingen dobbelte overlap-afsnit
        paras = [p for p in inp.vurdering.split("\n\n") if len(p) > 80]
        assert len(paras) == len(set(paras))
        assert inp.kilde_tekst == inp.indledning + "\n\n" + inp.vurdering

    def test_bruger_besked_afsnit(self, sample_rulings):
        inp = _fixture_input(sample_rulings)
        m = prompts.bygg_bruger_trin1(inp)
        for tag in ("<sagsmetadata>", "</sagsmetadata>", "<indledning>", "<naevnets_vurdering>", "</naevnets_vurdering>"):
            assert tag in m
        assert "havmiljøloven § 26, stk. 1" in m and "Søfartsstyrelsen" in m
        assert inp.vurdering in m  # ingen afkortning

    def test_klagen_afkortes_og_udelades_fra_kilde_tekst(self):
        lang_klage = "Afgørelsen er påklaget af en omboende.\n\n" + ("Klager anfører særlig påstand. " * 200)
        chunks = [
            {"nr": 0, "overskrift": "", "sektionstype": "afgoerelse", "tekst": "Nævnet stadfæster afgørelsen."},
            {"nr": 1, "overskrift": "1. Klagen", "sektionstype": "klagen", "tekst": lang_klage},
            {"nr": 2, "overskrift": "3. Nævnets bemærkninger", "sektionstype": "naevnets_vurdering",
             "tekst": "Nævnet vurderer, at tilladelsen er lovlig."},
        ]
        meta = {"id": "k1", "titel": "T", "dato": "2024-01-01", "jnr": ["24/00001"], "tekst": "alt",
                "lovomraader": [], "udfald": [], "hjemmel": [], "paaklagede": [], "emner": []}
        inp = inputs.byg_input(meta, chunks)
        assert inp.klagen and len(inp.klagen) <= inputs.KLAGEN_MAX_TEGN + 10 and inp.klagen.endswith("[…]")
        assert "Klager anfører særlig påstand" not in inp.kilde_tekst
        assert not verify.verificer_citat("Klager anfører særlig påstand.", inp.kilde_tekst).verificeret
        m = prompts.bygg_bruger_trin1(inp)
        assert "<klagen>" in m and "påklaget af en omboende" in m

    def test_fallback_hele_teksten(self):
        meta = {"id": "x", "titel": "T", "dato": None, "jnr": ["1/2"], "tekst": "Hele afgørelsen her.", "lovomraader": [],
                "udfald": [], "hjemmel": [], "paaklagede": [], "emner": []}
        inp = inputs.byg_input(meta, [])
        assert inp.fuld_tekst and inp.kilde_tekst == "Hele afgørelsen her."
        assert "<afgoerelsens_tekst>" in prompts.bygg_bruger_trin1(inp)

    def test_underafsnit_foelger_hovedafsnit(self):
        H = "3. Nævnets bemærkninger og afgørelse"
        ch = [{"nr": 0, "sektionstype": "afgoerelse", "overskrift": "", "tekst": "Intro"},
              {"nr": 1, "sektionstype": "klagen", "overskrift": "1. Klagen", "tekst": "K"},
              {"nr": 2, "sektionstype": "naevnets_vurdering", "overskrift": f"{H} > 3.1 Klageberettigelse", "tekst": "V1"},
              {"nr": 3, "sektionstype": "retsgrundlag", "overskrift": f"{H} > 3.2 Den retlige ramme", "tekst": "R"},
              {"nr": 4, "sektionstype": "bemaerkninger", "overskrift": f"{H} > 3.3 Nævnets bemærkninger", "tekst": "B"},
              {"nr": 5, "sektionstype": "andet", "overskrift": "4. Klagevejledning", "tekst": "X"}]
        inp = inputs.byg_input({"id": "x", "tekst": "hele"}, ch)
        assert not inp.fuld_tekst and inp.indledning == "Intro"
        assert [s["tekst"] for s in inp.sektioner] == ["V1", "R", "B"]

    def test_aeldre_format_giver_fuld_tekst(self):
        ch = [{"nr": 0, "sektionstype": "afgoerelse", "overskrift": "", "tekst": "Den 8. maj 2001 har nævnet truffet"},
              {"nr": 1, "sektionstype": "naevnets_vurdering", "overskrift": "Afgørelse", "tekst": "i henhold til ..."},
              {"nr": 2, "sektionstype": "klagen", "overskrift": "Klagen", "tekst": "... nævnets begrundelse sidst"}]
        inp = inputs.byg_input({"id": "x", "tekst": "hele teksten"}, ch)
        assert inp.fuld_tekst and inp.kilde_tekst == "hele teksten"

    def test_overlap_fjernes(self):
        ch = [{"nr": 0, "overskrift": "H", "tekst": "A\n\nB"}, {"nr": 1, "overskrift": "H", "tekst": "B\n\nC"}]
        assert inputs.saml_chunks(ch) == [{"overskrift": "H", "tekst": "A\n\nB\n\nC"}]

    def test_trin2_besked(self):
        u = [{"id": "a#rs1", "dato": "2020-01-01", "udfald": ["Stadfæstelse"], "spoergsmaal": "Q?", "praksisudsagn": "U",
              "vaegt": "central", "citat_verificeret": False, "afgoerende_fakta": ["f"]}]
        m = prompts.bygg_bruger_trin2("bestemmelse:x § 1", u)
        assert "[a#rs1]" in m and "citat_verificeret=nej" in m and "<praksisudsagn antal=\"1\" orden=\"kronologisk\">" in m

    @GRAF
    def test_input_fra_graf_readonly(self):
        afg = inputs.alle_afgoerelser()
        assert len(afg) > 3000
        ids = run.stratificeret_udtraek(afg, 6)
        res = inputs.byg_inputs(ids)
        assert set(res) == set(ids)
        for inp in res.values():
            assert inp.indledning and inp.metadata["titel"]
            assert inp.fuld_tekst or inp.vurdering
        # afgørelse uden Tekstafsnit -> fallback
        assert any(True for _ in res.values())


# --------------------------------------------------------------------------- verifikation

class TestVerify:
    def test_ordret(self):
        assert verify.verificer_citat(CITAT, KILDE).verificeret

    def test_whitespace_og_linjeskift(self):
        assert verify.verificer_citat("Nævnet  bemærker,\nat en nabo", KILDE).verificeret

    def test_bloede_bindestreger_og_citationstegn(self):
        kilde = "Klage­nævnet vurderer, at „støj-belastningen“ er – efter forholdene – væsentlig."
        assert verify.verificer_citat('Klagenævnet vurderer, at "støj-belastningen" er - efter forholdene - væsentlig.', kilde).verificeret

    def test_typografiske_apostroffer(self):
        assert verify.verificer_citat("nævnets 'skøn' er", "nævnets ’skøn’ er afgørende").verificeret

    def test_fodnotemarkoerer_ignoreres(self):
        assert verify.verificer_citat("efter loven er det", "efter loven[3] er det").verificeret

    def test_udeladelse(self):
        r = verify.verificer_citat("en nabo som udgangspunkt er klageberettiget … væsentligt påvirket af støj og lugt", KILDE)
        assert r.verificeret and r.metode == "med_udeladelser"
        assert verify.verificer_citat("en nabo som udgangspunkt er klageberettiget [...] væsentligt påvirket af støj", KILDE).verificeret

    def test_udeladelse_forkert_raekkefoelge(self):
        r = verify.verificer_citat("væsentligt påvirket af støj og lugt … en nabo som udgangspunkt er klageberettiget", KILDE)
        assert not r.verificeret

    def test_opfundet_citat(self):
        r = verify.verificer_citat("Nævnet fastslår, at alle naboer altid er klageberettigede.", KILDE)
        assert not r.verificeret and r.aarsag

    def test_kant(self):
        assert not verify.verificer_citat("", KILDE).verificeret
        assert not verify.verificer_citat("   ", KILDE).verificeret
        assert not verify.verificer_citat("…", KILDE).verificeret
        # for korte dele mellem udeladelser accepteres ikke (ville matche alt)
        assert not verify.verificer_citat("en … og", KILDE).verificeret
        assert verify.verificer_citat("… klageberettiget, når vedkommende bor tæt …", KILDE).verificeret
        assert verify.verificer_citat("x" * 600, "x" * 600).for_langt
        # Maks. tegnspænd ved udeladelse ("…"): fjerne dele må ikke godkendes, men nært match ved gentaget frase skal
        lang = "første del af sætningen " + ("fyldtekst " * 300) + "anden del af sætningen"
        r_lang = verify.verificer_citat("første del af sætningen … anden del af sætningen", lang)
        assert not r_lang.verificeret and "fra hinanden" in (r_lang.aarsag or "")
        lang_gentaget = "første del af sætningen " + ("fyldtekst " * 300) + "første del af sætningen og straks anden del af sætningen"
        assert verify.verificer_citat("første del af sætningen … anden del af sætningen", lang_gentaget).verificeret

    def test_bestemmelser_normaliseres(self):
        r = verify.normaliser_bestemmelser(["mbl § 24 a, stk. 2", "miljøbeskyttelseslovens § 24a", "habitatdirektivet artikel 6, stk. 3",
                                           "bekendtgørelse om noget ukendt"])
        keys = [x["key"] for x in r]
        assert keys[0] == "miljøbeskyttelsesloven § 24 a" and keys.count("miljøbeskyttelsesloven § 24 a") == 1
        assert "habitatdirektivet art. 6" in keys
        assert any(x["key"] is None and x["raw"].startswith("bekendtgørelse") for x in r)

    def test_henvisninger(self):
        assert verify.parse_henvisninger(["21/01234", "C-461/13", "dom C 0115/2009", "U 2015.123 H", "NMK-10-01185"]) == {
            "jnr": ["21/01234", "NMK-10-01185"], "domme": ["EU:C-461/13", "EU:C-115/09", "UFR:U.2015.123H"]}

    @GRAF
    def test_bestemmelse_findes_i_graf(self):
        r = verify.berig_bestemmelser(["mbl § 33", "mbl § 9999"])
        assert r[0]["i_graf"] is True and r[1]["i_graf"] is False


# --------------------------------------------------------------------------- udtræk + estimat

def _korpus(n=400):
    rng = random.Random(1)
    lov = ["Miljøbeskyttelsesloven"] * 5 + ["Miljøvurdering af konkrete projekter"] * 3 + ["Havmiljøloven", "Råstofloven"]
    ud = ["Stadfæstelse", "Ophævelse", "Afvisning", "Hjemvisning"]
    return [{"id": f"id{i:04d}", "jnr": [f"{i % 30:02d}/{i:05d}"], "dato": f"{rng.randint(1995, 2025)}-05-01",
             "lovomraader": [rng.choice(lov)], "udfald": [rng.choice(ud)], "tegn": rng.randint(2000, 90000)}
            for i in range(n)]


class TestUdtraek:
    def test_deterministisk_og_unikt(self):
        k = _korpus()
        a = run.stratificeret_udtraek(k, 40)
        assert a == run.stratificeret_udtraek(k, 40) and len(set(a)) == 40
        assert a != run.stratificeret_udtraek(k, 40, seed=7)

    def test_daekker_strata(self):
        k = _korpus()
        d = {x["id"]: x for x in k}
        a = run.stratificeret_udtraek(k, 40)
        assert {d[i]["lovomraader"][0] for i in a} >= {"Miljøbeskyttelsesloven", "Miljøvurdering af konkrete projekter", "Havmiljøloven"}
        assert len({run._aartiet(d[i]["dato"]) for i in a}) >= 3
        assert len({d[i]["udfald"][0] for i in a}) == 4

    def test_mere_end_korpus(self):
        assert len(run.stratificeret_udtraek(_korpus(10), 40)) == 10

    def test_opslag_via_jnr(self):
        k = _korpus(5)
        assert run._opsl_ids([k[2]["jnr"][0], k[1]["id"]], k) == [k[2]["id"], k[1]["id"]]
        with pytest.raises(ValueError):
            run._opsl_ids(["findes-ikke"], k)


class FakeCountClient:
    def __init__(self):
        self.kald = []
        self.messages = SimpleNamespace(count_tokens=self.count)

    def count(self, **kw):
        self.kald.append(kw)
        n = len(kw["messages"][0]["content"]) + sum(len(b["text"]) for b in kw["system"])
        return SimpleNamespace(input_tokens=int(n / 3))


def _reqs(n=20):
    sys_ = prompts.system_blokke("S" * 3000)
    return [llm.byg_request("claude-opus-5-5", sys_, "u" * (1000 + 500 * i), schema.output_format(schema.Afgoerelsesanalyse),
                            "medium", 16000) for i in range(n)]


class TestEstimat:
    def test_lokalt(self):
        e = llm.estimer("t", "claude-opus-5-5", _reqs(), 2500, True, client=None)
        chars = sum(len("S" * 3000) + len(r["messages"][0]["content"]) for r in _reqs())
        assert e.input_tokens == int(chars / 3.3) and e.output_tokens == 50000 and "lokalt" in e.metode
        forventet = (chars / 3.3 * 4 + 50000 * 20) / 1e6 * 0.5
        assert e.total_usd == pytest.approx(forventet, abs=0.01)

    def test_batch_er_halv_pris(self):
        a = llm.estimer("t", "claude-sonnet-5-5", _reqs(), 2500, True)
        b = llm.estimer("t", "claude-sonnet-5-5", _reqs(), 2500, False)
        assert b.total_usd == pytest.approx(2 * a.total_usd, abs=0.02)

    def test_priser(self):
        assert llm.omkostning("claude-opus-5-5", 1e6, 1e6, False)["total_usd"] == 24.0
        assert llm.omkostning("claude-haiku-5-5", 1e6, 1e6, True)["total_usd"] == 0.3
        assert llm.pris_for("claude-opus-5-5-20260601") == config.LLM_PRISER["claude-opus-5-5"]
        assert llm.pris_for("claude-opus-4-6") == config.LLM_PRISER["claude-opus-5-5"]
        with pytest.raises(ValueError):
            llm.pris_for("claude-xyz")

    def test_count_tokens_udsnit_skaleres(self):
        c = FakeCountClient()
        e = llm.estimer("t", "claude-opus-5-5", _reqs(40), 2500, True, client=c, sample=5)
        assert len(c.kald) == 5 and "count_tokens" in e.metode
        assert "tool_choice" not in c.kald[0] and "thinking" not in c.kald[0]
        chars = sum(3000 + len(r["messages"][0]["content"]) for r in _reqs(40))
        assert e.input_tokens == pytest.approx(chars / 3, rel=0.01)

    def test_count_tokens_fejl_giver_lokalt_fald_tilbage(self):
        class Daarlig:
            messages = SimpleNamespace(count_tokens=lambda **kw: (_ for _ in ()).throw(RuntimeError("ingen nøgle")))
        e = llm.estimer("t", "claude-opus-5-5", _reqs(), 2500, True, client=Daarlig())
        assert "lokalt" in e.metode and "ingen nøgle" in e.noter

    def test_klient_bruger_eksplicit_base_url(self, monkeypatch):
        monkeypatch.setenv("ANTHROPIC_BASE_URL", "https://fremmed.example")
        monkeypatch.setenv("MFKN_ANTHROPIC_API_KEY", "sk-test")
        monkeypatch.delenv("MFKN_ANTHROPIC_BASE_URL", raising=False)
        c = llm.make_client()
        assert str(c.base_url).rstrip("/") == config.ANTHROPIC_BASE_URL.rstrip("/")
        assert c.api_key == "sk-test"


# --------------------------------------------------------------------------- batch-flow med fake client

def msg(text=None, stop="end_turn", cat=None, usage=(1000, 500)):
    content = [SimpleNamespace(type="thinking", thinking="")] + ([SimpleNamespace(type="text", text=text)] if text is not None else [])
    return SimpleNamespace(stop_reason=stop, content=content, stop_details=SimpleNamespace(category=cat) if cat else None,
                           usage=SimpleNamespace(input_tokens=usage[0], output_tokens=usage[1],
                                                 cache_creation_input_tokens=0, cache_read_input_tokens=900))


def res(cid, type_="succeeded", message=None, err=None):
    r = SimpleNamespace(type=type_)
    if message is not None:
        r.message = message
    if err:
        r.error = SimpleNamespace(error=SimpleNamespace(type=err, message="boom"))
    return SimpleNamespace(custom_id=cid, result=r)


class FakeBatches:
    def __init__(self, svar_fn):
        self.svar_fn = svar_fn
        self.oprettet = {}
        self.retrieves = 0

    def create(self, requests):
        bid = f"msgbatch_{len(self.oprettet) + 1}"
        self.oprettet[bid] = requests
        return SimpleNamespace(id=bid, processing_status="in_progress")

    def retrieve(self, bid):
        self.retrieves += 1
        st = "ended" if self.retrieves >= 3 else "in_progress"
        return SimpleNamespace(id=bid, processing_status=st,
                               request_counts=SimpleNamespace(processing=1, succeeded=0, errored=0))

    def results(self, bid):
        rs = [self.svar_fn(r["custom_id"]) for r in self.oprettet[bid]]
        random.Random(3).shuffle(rs)  # vilkårlig rækkefølge
        return iter(rs)


class FakeClient:
    def __init__(self, svar_fn):
        self.messages = SimpleNamespace(batches=FakeBatches(svar_fn), count_tokens=lambda **kw: SimpleNamespace(input_tokens=100),
                                        create=self.create, stream=self.stream)
        self.direkte = []
        self.svar_fn = svar_fn

    def create(self, **kw):
        self.direkte.append(kw)
        return self.svar_fn(kw["_id"]).result.message if "_id" in kw else self.svar_fn("direkte").result.message

    def stream(self, **kw):
        raise AssertionError("streaming ikke forventet ved max_tokens ≤ 16000")


def _inp(i: str) -> AnalyseInput:
    return AnalyseInput(id=i, metadata={"titel": f"Afg {i}", "dato": "2022-03-04", "jnr": [f"22/{i[-5:]}"], "url": "https://x/" + i,
                                        "lovomraader": ["Miljøbeskyttelsesloven"], "udfald": ["Stadfæstelse"], "hjemmel": [],
                                        "paaklagede": [], "emner": ["støj"]},
                        indledning="Indledning.", vurdering=KILDE)


IDS = [f"afg-{k}-0000{k}" for k in "abcdef"]


@pytest.fixture
def miljoe(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "LLM_DIR", tmp_path / "llm")
    monkeypatch.setattr(run, "alle_afgoerelser", lambda: [{"id": i, "jnr": [f"22/{i[-5:]}"], "dato": "2022-01-01",
                                                          "lovomraader": ["Miljøbeskyttelsesloven"], "udfald": ["Stadfæstelse"]}
                                                         for i in IDS])
    monkeypatch.setattr(run, "byg_inputs", lambda ids: {i: _inp(i) for i in ids if i in IDS})
    return tmp_path


def blandet(cid):
    k = cid.split("-")[1]
    if k == "a":
        return res(cid, message=msg(json.dumps(analyse_dict(2))))
    if k == "b":  # ok skema, men opfundet citat -> gemmes, citat ikke verificeret
        return res(cid, message=msg(json.dumps(analyse_dict(1, retsspoergsmaal=[rs_dict(citat="Noget nævnet aldrig har skrevet i afgørelsen.")]))))
    if k == "c":
        return res(cid, "errored", err="overloaded_error")
    if k == "d":
        return res(cid, message=msg(None, stop="refusal", cat="bio"))
    if k == "e":
        return res(cid, message=msg('{"resume": "afkortet', stop="max_tokens"))
    return res(cid, message=msg('{"ikke": "skemaet"}'))


class TestBatchFlow:
    def test_uden_yes_kun_estimat(self, miljoe):
        c = FakeClient(blandet)
        out = []
        r = run.analyse(ids=IDS, client=c, out=out.append)
        assert r["afventer_bekraeftelse"] and not c.messages.batches.oprettet
        assert any("Estimat" in x for x in out) and any("--yes" in x for x in out)
        assert not (miljoe / "llm" / "analyse").exists()

    def test_hele_flowet(self, miljoe):
        c = FakeClient(blandet)
        sleeps = []
        r = run.analyse(ids=IDS, yes=True, client=c, graf_opslag=False, sleep=sleeps.append, out=lambda s: None)
        # request-form
        (bid, reqs), = c.messages.batches.oprettet.items()
        assert len(reqs) == 6 and {x["custom_id"] for x in reqs} == set(IDS)
        p = reqs[0]["params"]
        assert p["model"] == "claude-opus-5-5" and p["output_config"]["effort"] == "medium"
        assert p["output_config"]["format"]["type"] == "json_schema"
        assert "thinking" not in p and "tool_choice" not in p
        assert p["system"][0]["cache_control"] == {"type": "ephemeral"}
        assert p["messages"] == [{"role": "user", "content": prompts.bygg_bruger_trin1(_inp(p and reqs[0]["custom_id"]))}]
        # poll med backoff
        assert len(sleeps) == 2 and sleeps[1] > sleeps[0]
        # resultater nøglet på custom_id
        fejl = r["fejl"]
        assert {k: v["type"] for k, v in fejl.items()} == {IDS[2]: "api_fejl", IDS[3]: "refusal", IDS[4]: "max_tokens",
                                                           IDS[5]: "skema"}
        assert r["analyseret"] == 2
        a = json.loads(run.analyse_fil(IDS[0]).read_text())
        assert a["status"] == "ok" and a["model"] == "claude-opus-5-5" and a["prompt_version"] == prompts.PROMPT_VERSION
        assert a["batch_id"] == bid and a["usage"]["output_tokens"] == 500 and a["stop_reason"] == "end_turn"
        assert all(v["citat_verificeret"] for v in a["verifikation"])
        assert a["verifikation"][0]["bestemmelser"][0]["key"] == "miljøbeskyttelsesloven § 33"
        assert a["verifikation"][0]["henvisninger"] == {"jnr": ["21/01234"], "domme": ["EU:C-461/13"]}
        b = json.loads(run.analyse_fil(IDS[1]).read_text())
        assert b["status"] == "ok" and not b["verifikation"][0]["citat_verificeret"]
        for i in IDS[2:]:
            assert json.loads(run.analyse_fil(i).read_text())["status"] == "fejl"
        assert json.loads((miljoe / "llm" / "fejl_analyse.json").read_text()).keys() == fejl.keys()
        assert json.loads((miljoe / "llm" / "batches.json").read_text())[bid]["behandlet"] is True
        assert r["kvalitet"]["andel_citater_verificeret"] == pytest.approx(2 / 3)

    def test_inkrementel_og_genkoersel_af_fejl(self, miljoe):
        run.analyse(ids=IDS, yes=True, client=FakeClient(blandet), graf_opslag=False, sleep=lambda s: None, out=lambda s: None)
        c2 = FakeClient(lambda cid: res(cid, message=msg(json.dumps(analyse_dict(1)))))
        run.analyse(ids=IDS, yes=True, client=c2, graf_opslag=False, sleep=lambda s: None, out=lambda s: None)
        (reqs,) = c2.messages.batches.oprettet.values()
        assert {x["custom_id"] for x in reqs} == set(IDS[2:])  # kun fejlede genkøres
        assert all(run.er_gyldig(json.loads(run.analyse_fil(i).read_text()), "claude-opus-5-5") for i in IDS)
        # anden model / ny prompt-version -> ikke gyldig
        assert not run.er_gyldig(json.loads(run.analyse_fil(IDS[0]).read_text()), "claude-sonnet-5-5")
        assert not run.er_gyldig(json.loads(run.analyse_fil(IDS[0]).read_text()), "claude-opus-5-5", "praksis-v0")
        c3 = FakeClient(lambda cid: res(cid, message=msg(json.dumps(analyse_dict(1)))))
        r = run.analyse(ids=IDS, yes=True, client=c3, graf_opslag=False, out=lambda s: None)
        assert r["analyseret"] == 0 and not c3.messages.batches.oprettet

    def test_resume(self, miljoe):
        c = FakeClient(blandet)

        class Afbrudt(Exception):
            pass

        def sleep(_):
            raise Afbrudt

        with pytest.raises(Afbrudt):
            run.analyse(ids=IDS, yes=True, client=c, graf_opslag=False, sleep=sleep, out=lambda s: None)
        (bid,) = c.messages.batches.oprettet
        assert not run.analyse_fil(IDS[0]).exists()
        r = run.analyse(resume=bid, client=c, graf_opslag=False, sleep=lambda s: None, out=lambda s: None)
        assert r["analyseret"] == 2 and len(r["fejl"]) == 4
        with pytest.raises(ValueError):
            run.analyse(resume="msgbatch_findes_ikke", client=c, out=lambda s: None)

    def test_manglende_resultat_i_batch(self, miljoe):
        c = FakeClient(lambda cid: res(cid, message=msg(json.dumps(analyse_dict(1)))))
        orig = c.messages.batches.results
        c.messages.batches.results = lambda bid: (r for r in orig(bid) if r.custom_id != IDS[0])
        r = run.analyse(ids=IDS, yes=True, client=c, graf_opslag=False, sleep=lambda s: None, out=lambda s: None)
        assert r["fejl"][IDS[0]]["type"] == "intet_resultat"

    def test_batch_deles_ved_10000(self, miljoe, monkeypatch):
        monkeypatch.setattr(config, "BATCH_MAX_REQUESTS", 4)
        c = FakeClient(lambda cid: res(cid, message=msg(json.dumps(analyse_dict(1)))))
        run.analyse(ids=IDS, yes=True, client=c, graf_opslag=False, sleep=lambda s: None, out=lambda s: None)
        assert [len(v) for v in c.messages.batches.oprettet.values()] == [4, 2]

    def test_direkte_mode(self, miljoe):
        c = FakeClient(lambda cid: res(cid, message=msg(json.dumps(analyse_dict(1)))))
        r = run.analyse(ids=IDS[:2], yes=True, mode="direkte", client=c, graf_opslag=False, out=lambda s: None)
        assert r["analyseret"] == 2 and len(c.direkte) == 2 and not c.messages.batches.oprettet
        assert "thinking" not in c.direkte[0] and c.direkte[0]["output_config"]["effort"] == "medium"

    def test_pilot(self, miljoe):
        c = FakeClient(blandet)
        r = run.analyse(pilot=3, client=c, out=lambda s: None)
        assert r["afventer_bekraeftelse"] and r["valgt"] == 3

    def test_stop_reason_tjekkes_foer_indhold(self):
        # refusal med tekstblok må ikke parses som svar
        s = llm.laes_besked(msg(json.dumps(analyse_dict()), stop="refusal", cat="cyber"))
        assert not s.ok and s.fejltype == "refusal" and "cyber" in s.detalje
        assert llm.laes_besked(msg(json.dumps(analyse_dict()), stop="max_tokens")).fejltype == "max_tokens"
        assert llm.laes_besked(msg(None)).fejltype == "tomt_svar"


# --------------------------------------------------------------------------- trin 2

def _an_rec(afg_id, n_rs=1, bestemmelser=("miljøbeskyttelsesloven § 33",), dato="2021-05-05", emner=("støj",)):
    rs = [rs_dict(spoergsmaal=f"Spørgsmål {afg_id} {k}", praksisudsagn=f"Udsagn {afg_id} {k}") for k in range(n_rs)]
    return {"id": afg_id, "status": "ok", "model": "claude-opus-5-5", "prompt_version": prompts.PROMPT_VERSION,
            "afgoerelse": {"dato": dato, "udfald": ["Stadfæstelse"], "emner": list(emner), "jnr": ["1/1"]},
            "analyse": analyse_dict(n_rs, retsspoergsmaal=rs),
            "verifikation": [{"citat_verificeret": True, "bestemmelser": [{"key": k} for k in bestemmelser],
                              "henvisninger": {"jnr": [], "domme": []}} for _ in rs]}


class TestTrin2:
    def test_gruppering(self):
        an = {f"a{i}": _an_rec(f"a{i}") for i in range(4)}
        an["b1"] = _an_rec("b1", bestemmelser=("miljøbeskyttelsesloven § 9",))
        an["e1"] = _an_rec("e1", bestemmelser=(), emner=("lugt",))
        g = run.byg_grupper(an, min_udsagn=3)
        assert [x["navn"] for x in g] == ["bestemmelse:miljøbeskyttelsesloven § 33"]
        assert {u["id"] for u in g[0]["udsagn"]} == {f"a{i}#rs1" for i in range(4)}
        g2 = run.byg_grupper({**an, **{f"e{i}": _an_rec(f"e{i}", bestemmelser=(), emner=("lugt",)) for i in range(2, 5)}}, 3)
        assert "emne:lugt" in [x["navn"] for x in g2]

    def test_klyngedel_deterministisk_og_begraenset(self):
        import numpy as np
        rng = np.random.default_rng(0)
        v = np.vstack([rng.normal(loc=c, scale=0.05, size=(120, 8)) for c in (np.eye(8)[0], np.eye(8)[1], np.eye(8)[2])])
        k = run.klyngedel(v, 150)
        assert all(len(x) <= 150 for x in k) and sorted(i for x in k for i in x) == list(range(360))
        assert k == run.klyngedel(v, 150)
        # de tre naturlige klynger holdes adskilt
        assert all(len({i // 120 for i in x}) == 1 for x in k)

    def test_store_grupper_klyngedeles(self):
        an = {f"a{i:03d}": _an_rec(f"a{i:03d}") for i in range(200)}
        import numpy as np
        def embed(texts):
            return [np.eye(4)[hash(t) % 4] + 0.01 * (i % 7) for i, t in enumerate(texts)]
        g = run.byg_grupper(an, 3, embed_fn=embed, max_gruppe=60)
        assert len(g) >= 4 and all(len(x["udsagn"]) <= 60 for x in g)
        assert sum(len(x["udsagn"]) for x in g) == 200
        assert len({x["id"] for x in g}) == len(g)

    def test_stabil_inddeling_beholder_klynger_ved_nye_udsagn(self):
        import numpy as np
        def embed(texts):
            return [np.eye(4)[hash(t) % 4] + 0.01 * (i % 7) for i, t in enumerate(texts)]
        an = {f"a{i:03d}": _an_rec(f"a{i:03d}") for i in range(200)}
        g1 = run.byg_grupper(an, 3, embed_fn=embed, max_gruppe=60)
        anker = {}
        for g in g1:
            anker.setdefault((g["type"], g["key"]), {})[g["klynge"]] = {u["id"] for u in g["udsagn"]}
        nye = {f"b{i:03d}": _an_rec(f"b{i:03d}") for i in range(5)}
        g2 = run.byg_grupper({**an, **nye}, 3, embed_fn=embed, max_gruppe=60, anker=anker)
        assert [g["id"] for g in g2] == [g["id"] for g in g1]  # samme klynger og navne
        foer = {g["id"]: {u["id"] for u in g["udsagn"]} for g in g1}
        efter = {g["id"]: {u["id"] for u in g["udsagn"]} for g in g2}
        assert all(foer[k] <= efter[k] for k in foer)  # ingen udsagn er flyttet
        aendret = [k for k in foer if foer[k] != efter[k]]
        assert 1 <= len(aendret) <= 5 and sum(len(efter[k] - foer[k]) for k in foer) == 5
        # uden anker klyngedeles der forfra
        assert sum(len(g["udsagn"]) for g in run.byg_grupper({**an, **nye}, 3, embed_fn=embed, max_gruppe=60)) == 205

    def test_stabil_udelt_gruppe_inden_for_tolerance(self):
        an = {f"a{i:02d}": _an_rec(f"a{i:02d}") for i in range(10)}
        g1 = run.byg_grupper(an, 3, max_gruppe=10)
        anker = {(g1[0]["type"], g1[0]["key"]): {None: {u["id"] for u in g1[0]["udsagn"]}}}
        an2 = {**an, "b1": _an_rec("b1"), "b2": _an_rec("b2")}
        g2 = run.byg_grupper(an2, 3, max_gruppe=10, anker=anker)  # 12 <= 10 * 1,25: forbliver udelt
        assert len(g2) == 1 and g2[0]["id"] == g1[0]["id"] and len(g2[0]["udsagn"]) == 12

    def _linje(self, **kw):
        d = {"titel": "T", "gaeldende_praksis": "Praksis [a0#rs1]", "udvikling": None, "styrke": "begyndende",
             "aktualitet": "gaeldende", "aktualitet_begrundelse": None, "ledende": ["a0#rs1"], "stoettende": ["a1#rs1"], "afvigende": []}
        d.update(kw)
        return d

    def test_id_validering(self):
        g = run.byg_grupper({f"a{i}": _an_rec(f"a{i}") for i in range(3)}, 3)[0]
        ok = llm.Svar(True, tekst=json.dumps({"linjer": [self._linje()]}), stop_reason="end_turn", usage={})
        r = run.behandl_svar_trin2(g, ok, model="m", prompt_version="v", batch_id="b")
        assert r["status"] == "ok" and r["linjer"][0]["id"].endswith("-1")
        daarlig = llm.Svar(True, tekst=json.dumps({"linjer": [self._linje(stoettende=["opfundet#rs9"])]}), stop_reason="end_turn", usage={})
        r = run.behandl_svar_trin2(g, daarlig, model="m", prompt_version="v", batch_id="b")
        assert r["status"] == "fejl" and r["fejltype"] == "ugyldige_id" and "opfundet#rs9" in r["fejl"]
        dup = llm.Svar(True, tekst=json.dumps({"linjer": [self._linje(stoettende=["a0#rs1", "a1#rs1"])]}), stop_reason="end_turn", usage={})
        r = run.behandl_svar_trin2(g, dup, model="m", prompt_version="v", batch_id="b")
        assert r["linjer"][0]["stoettende"] == ["a1#rs1"]  # id kun på én liste
        assert run.behandl_svar_trin2(g, llm.Svar(False, "refusal"), model="m", prompt_version="v", batch_id=None)["status"] == "fejl"

    def test_aliaser_oversaettes_tilbage(self):
        g = run.byg_grupper({f"a{i}": _an_rec(f"a{i}") for i in range(3)}, 3)[0]
        al = run.aliaser(g)
        assert sorted(al.values()) == ["U1", "U2", "U3"]
        m = prompts.bygg_bruger_trin2(g["navn"], g["udsagn"], "", al)
        assert "[U1]" in m and "#rs1]" not in m
        u1, u2 = (next(i for i, a in al.items() if a == x) for x in ("U1", "U2"))
        svar = llm.Svar(True, tekst=json.dumps({"linjer": [self._linje(
            gaeldende_praksis="Praksis [U1], jf. U2#rs1", ledende=["U1#rs1"], stoettende=["[U2]"])]}), stop_reason="end_turn", usage={})
        r = run.behandl_svar_trin2(g, svar, model="m", prompt_version="v", batch_id="b")
        assert r["status"] == "ok", r.get("fejl")
        l = r["linjer"][0]
        assert l["ledende"] == [u1] and l["stoettende"] == [u2] and l["gaeldende_praksis"] == f"Praksis [{u1}], jf. {u2}"
        forkert = llm.Svar(True, tekst=json.dumps({"linjer": [self._linje(ledende=["U9"], stoettende=[])]}),
                           stop_reason="end_turn", usage={})
        assert run.behandl_svar_trin2(g, forkert, model="m", prompt_version="v", batch_id="b")["fejltype"] == "ugyldige_id"

    def test_hele_trin2_batch(self, miljoe):
        an = {f"a{i}": _an_rec(f"a{i}") for i in range(4)}
        an["a0"]["analyse"]["praksisaendring"] = {"aendres": True, "begrundelse": "ny linje"}
        # Læg en forældet gruppefil, som skal ryddes ved fejlfri kørsel
        stale = llm.llm_dir("praksislinjer", "pl-foraeldet.json")
        llm.skriv_json(stale, {"id": "pl-foraeldet", "status": "ok", "linjer": []})

        def svar(cid):
            return res(cid, message=msg(json.dumps({"linjer": [self._linje(stoettende=["a1#rs1", "a2#rs1"])]})))
        c = FakeClient(svar)
        r = run.praksislinjer(model="claude-sonnet-5-5", yes=True, client=c, analyser=an, sleep=lambda s: None, out=lambda s: None)
        assert r["koert"] == 1 and r["praksislinjer"] == 1 and not r["fejl"]
        # forældede gruppefiler arkiveres (flyttes til data/llm/arkiv), før batchen sendes
        assert not stale.exists() and (stale.parent.parent / "arkiv" / "praksislinjer-foraeldet" / stale.name).exists()
        (reqs,) = c.messages.batches.oprettet.values()
        assert reqs[0]["params"]["output_config"]["effort"] == "high" and reqs[0]["params"]["model"] == "claude-sonnet-5-5"
        user_txt = reqs[0]["params"]["messages"][0]["content"]
        assert "sag:" in user_txt and "svar:" in user_txt and "praksisændring: ja — ny linje" in user_txt
        (rec,) = run.laes_praksislinjer()
        assert rec["input_hash"] and rec["model"] == "claude-sonnet-5-5" and rec["linjer"][0]["ledende"] == ["a0#rs1"]
        # inkrementel: samme input -> intet nyt
        c2 = FakeClient(svar)
        r2 = run.praksislinjer(model="claude-sonnet-5-5", yes=True, client=c2, analyser=an, out=lambda s: None)
        assert r2["koert"] == 0 and not c2.messages.batches.oprettet
        # opdateret indhold på samme id -> input_hash ændres og udløser ny kørsel
        an["a0"]["analyse"]["retsspoergsmaal"][0]["praksisudsagn"] = "Opdateret praksisudsagn."
        c3 = FakeClient(svar)
        r3 = run.praksislinjer(model="claude-sonnet-5-5", yes=True, client=c3, analyser=an, sleep=lambda s: None, out=lambda s: None)
        assert r3["koert"] == 1

    def test_trin2_uden_yes(self, miljoe):
        an = {f"a{i}": _an_rec(f"a{i}") for i in range(4)}
        out = []
        r = run.praksislinjer(client=FakeClient(blandet), analyser=an, out=out.append)
        assert r["afventer_bekraeftelse"] and any("Estimat" in x for x in out)

    def test_reparer_tekst_refs(self):
        rigtig = "7eb61587-d273-458c-b321-2df63722a63e#rs3"
        slafejl = "7eb61587-d433-4f42-9616-51b26327909e#rs3"
        uden_bindestreg = "7eb61587-d273458c-b321-2df63722a63e#rs3"
        assert run._reparer_id(slafejl, {rigtig}) == rigtig
        assert run._reparer_id(uden_bindestreg, {rigtig}) == rigtig
        assert run._reparer_id("7eb61587#rs3", {rigtig}) == "7eb61587#rs3"  # forkortet id rettes ikke
        assert run._reparer_tekst_refs(f"Se [{slafejl}].", {rigtig}) == f"Se [{rigtig}]."
        # Uden entydig match røres teksten ikke
        assert run._reparer_tekst_refs(f"Se [{slafejl}].", {"aaaaaaaa-0000-0000-0000-000000000000#rs3"}) == f"Se [{slafejl}]."


# --------------------------------------------------------------------------- review (HTML)

def test_gennemgang_html(tmp_path):
    from mfkn_graph.praksis import review
    a = _an_rec("afg-a-00001")
    a["analyse"]["retsspoergsmaal"][0]["citat"] = "<b>opfundet</b>"
    a["verifikation"][0].update(citat_verificeret=False, citat_aarsag="findes ikke i teksten", bestemmelser=[
        {"raw": "mbl § 33", "key": "miljøbeskyttelsesloven § 33", "i_graf": True}])
    a["afgoerelse"].update(titel="Titel", url="https://x/1")
    b = _an_rec("afg-b-00002")
    p = review.gennemgang(ud=tmp_path / "g.html", analyser={"afg-a-00001": a, "afg-b-00002": b})
    h = p.read_text(encoding="utf-8")
    assert 'class="fejl"' in h and 'class="ok"' in h and "&lt;b&gt;opfundet" in h and "<b>opfundet" not in h
    assert h.count('type="radio"') == 6 and "Eksportér vurderinger" in h and 'href="https://x/1"' in h
    assert f'"mfkn-gennemgang-{prompts.PROMPT_VERSION}"' in h
    assert "http://" not in h.replace("https://x/", "") and "<script src" not in h


# --------------------------------------------------------------------------- MCP-værktøjer

class TestVaerktoejer:
    def test_svarer_pent_uden_data(self, monkeypatch):
        from mfkn_graph.tools import queries as q
        monkeypatch.setattr(q, "_antal_praksis", lambda label: 0)
        for r in (q.praksislinjer(bestemmelse="mbl § 33"), q.hent_praksislinje("pl-x"), q.soeg_retsspoergsmaal("støj")):
            assert r["resultater"] == [] and r["antal_i_alt"] == 0
            assert "endnu ikke indlæst" in r["bemaerkning"] and "load-praksis" in r["bemaerkning"]

    def test_registreret_i_mcp_og_instructions(self):
        from mfkn_graph import mcp_server
        for n in ("praksislinjer", "hent_praksislinje", "soeg_retsspoergsmaal"):
            assert callable(getattr(mcp_server, n))
        assert "SYNTESER" in mcp_server.INSTRUCTIONS and "praksislinjer" in mcp_server.INSTRUCTIONS

    @GRAF
    def test_graf_uden_praksisdata(self):
        from mfkn_graph.tools import queries as q
        if q._antal_praksis("Retsspoergsmaal"):
            pytest.skip("grafen har allerede praksisdata")
        assert "endnu ikke indlæst" in q.praksislinjer()["bemaerkning"]
        r = q.hent_afgoerelse(jnr="23/04985")
        assert "analyse" not in r  # ingen analyse indlæst -> ingen nøgle, ingen fejl


# --------------------------------------------------------------------------- QA-rettelser

class TestRettelser:
    def test_laes_og_anvend_rettelser(self, tmp_path):
        from mfkn_graph.praksis import rettelser as rt
        p = tmp_path / "rettelser.json"
        p.write_text(json.dumps({
            "beskrivelse": "test",
            "rettelser": [
                {"id": "pl-1", "vurdering": "delvis_korrekt", "dato": "2026-04-01", "kilde": "review",
                 "begrundelse": "præciseret", "input_hash": "h1",
                 "felter": {"titel": "Rettet titel", "aktualitet": "forladt", "ledende": ["ignoreres"]}},
                {"id": "pl-2", "vurdering": "korrekt", "dato": "2026-04-02", "kilde": "review",
                 "begrundelse": "ok", "input_hash": "h2", "felter": {}},
            ]
        }), encoding="utf-8")
        m = rt.laes_rettelser(p)
        assert set(m) == {"pl-1", "pl-2"}

        base = {"id": "pl-1", "titel": "Gammel", "gaeldende_praksis": "Tekst", "aktualitet": "gaeldende", "ledende": ["a#rs1"]}
        # Match på input_hash -> rettelse anvendes, men ikke-tilladt felt ("ledende") ignoreres
        r1, anv1 = rt.anvend_rettelse(base, m["pl-1"], "h1")
        assert anv1 is True and r1["titel"] == "Rettet titel" and r1["aktualitet"] == "forladt"
        assert r1["ledende"] == ["a#rs1"] and r1["kontrol_status"] == "rettet" and r1["kontrol_dato"] == "2026-04-01"

        # Ændret input_hash -> foraeldet_kontrol, original tekst bevares
        r_stale, anv_stale = rt.anvend_rettelse(base, m["pl-1"], "h_ny")
        assert anv_stale is False and r_stale["titel"] == "Gammel" and r_stale["kontrol_status"] == "foraeldet_kontrol"

        # Bekræftet uden feltrettelser
        r2, anv2 = rt.anvend_rettelse({"id": "pl-2", "titel": "T2"}, m["pl-2"], "h2")
        assert anv2 is False and r2["kontrol_status"] == "bekraeftet"

        # Ukontrolleret
        r3, anv3 = rt.anvend_rettelse({"id": "pl-3", "titel": "T3"}, None, "h3")
        assert anv3 is False and r3["kontrol_status"] == "ukontrolleret"


# --------------------------------------------------------------------------- klagertype backfill

class TestKlagertype:
    @pytest.mark.parametrize("klagen,forv", [
        ("Afgørelsen er den 15. december 2020 påklaget til Miljø- og Fødevareklagenævnet af Danmarks Naturfredningsforening.", ["forening"]),
        ("Afgørelsen er den 13. april 2025 påklaget til Miljø- og Fødevareklagenævnet af en grundejerforening.", ["forening"]),
        ("Afgørelsen er den 1. maj 2024 påklaget af [Forening1], der er repræsenteret ved advokat.", ["forening"]),
        ("Afgørelsen er den 31. oktober 2025 påklaget til Miljø- og Fødevareklagenævnet af en omboende.", ["nabo"]),
        ("Klagen er den 23. juni 2026 indgivet til Miljø- og Fødevareklagenævnet af to naboer til virksomheden (én samlet klage).", ["nabo"]),
        ("Miljøstyrelsens afgørelse er påklaget af Fredericia Kommune (klager 1) og Danmarks Naturfredningsforening (klager 2).", ["forening", "myndighed"]),
        ("Aarhus Kommunes afgørelse er den 5. maj 2025 påklaget til nævnet af en borger i Kolding Kommune.", ["borger"]),
        ("Afgørelsen er påklaget af ansøger, der er repræsenteret ved advokat.", ["ansoeger"]),
        ("Afgørelsen er påklaget af en omkringliggende virksomhed.", ["virksomhed"]),
        # Tvetydige klagere overlades bevidst til pas B (returnerer [])
        ("Afgørelsen er den 5. august 2025 påklaget til Miljø- og Fødevareklagenævnet af ejendommens ejer, der er repræsenteret ved advokat.", []),
        ("Afgørelsen er den 1. juni 2024 påklaget af vandværket, der er repræsenteret ved advokat.", []),
        ("Afgørelsen er påklaget af [V2], som er repræsenteret ved advokat.", []),
        ("Afgørelsen er påklaget af en lodsejer og en lokal forening.", []),
    ])
    def test_regex_klagertyper(self, klagen, forv):
        from mfkn_graph.praksis import klagertype as kt
        assert kt.gaet_klagertyper_regex(klagen) == forv

    def test_udfyld_pas_a_og_pas_b(self, miljoe):
        from mfkn_graph.praksis import klagertype as kt

        for aid in ("afg-1", "afg-2", "afg-3"):
            rec = _an_rec(aid)
            rec["analyse"]["klagertyper"] = ["ukendt"]
            llm.skriv_json(run.analyse_fil(aid), rec)
        # afg-4 er allerede kendt -> må ikke berøres
        rec4 = _an_rec("afg-4")
        rec4["analyse"]["klagertyper"] = ["nabo"]
        llm.skriv_json(run.analyse_fil("afg-4"), rec4)

        tekster = {
            "afg-1": {"titel": "T1", "indledning": "Stadfæstelse", "klagen": "Afgørelsen er påklaget af Danmarks Naturfredningsforening."},
            "afg-2": {"titel": "T2", "indledning": "Afslag på ansøgning om tilladelse.", "klagen": "Afgørelsen er påklaget af ejendommens ejer."},
            "afg-3": {"titel": "T3", "indledning": "Ophævelse", "klagen": "Klagen indeholder ingen oplysning om hvem der klager."},
        }
        # Pas A alene (gratis): løser afg-1, lader afg-2 og afg-3 stå til pas B
        r_a = kt.udfyld_klagertyper(tekst_kilde=lambda ids: {i: tekster[i] for i in ids if i in tekster}, out=lambda s: None)
        assert r_a["ukendt_foer"] == 3 and r_a["regex_loest"] == 1 and r_a["stadig_ukendt"] == 2
        a1 = llm.laes_json(run.analyse_fil("afg-1"))
        assert a1["analyse"]["klagertyper"] == ["forening"] and a1["klagertype_kilde"] == "regex"

        # Pas B uden --yes: returnerer estimat og opretter ingen batch
        c_est = FakeClient(lambda cid: res(cid, message=msg('{"klagertyper": ["ansoeger"]}')))
        r_est = kt.udfyld_klagertyper(med_llm=True, yes=False, client=c_est,
                                      tekst_kilde=lambda ids: {i: tekster[i] for i in ids if i in tekster}, out=lambda s: None)
        assert r_est["afventer_bekraeftelse"] and not c_est.messages.batches.oprettet

        # Pas B med --yes (Haiku batch): løser afg-2 -> ansoeger, afg-3 forbliver ukendt
        def haiku_svar(cid):
            return res(cid, message=msg(json.dumps({"klagertyper": ["ansoeger"] if cid == "afg-2" else ["ukendt"]})))
        c_b = FakeClient(haiku_svar)
        r_b = kt.udfyld_klagertyper(med_llm=True, yes=True, client=c_b, sleep=lambda s: None,
                                    tekst_kilde=lambda ids: {i: tekster[i] for i in ids if i in tekster}, out=lambda s: None)
        assert r_b["llm_loest"] == 1 and r_b["stadig_ukendt"] == 1 and not r_b["fejl"]
        (reqs,) = c_b.messages.batches.oprettet.values()
        assert reqs[0]["params"]["model"] == kt.DEFAULT_KLAGERTYPE_MODEL
        a2 = llm.laes_json(run.analyse_fil("afg-2"))
        assert a2["analyse"]["klagertyper"] == ["ansoeger"] and a2["klagertype_kilde"] == f"llm:{kt.DEFAULT_KLAGERTYPE_MODEL}"
        a3 = llm.laes_json(run.analyse_fil("afg-3"))
        assert a3["analyse"]["klagertyper"] == ["ukendt"] and "klagertype_kilde" not in a3


# --------------------------------------------------------------------------- load mod Neo4j (skriver test-noder)

@LOAD
class TestLoad:
    P = "test-"

    @pytest.fixture
    def graf(self):
        from mfkn_graph.tools import db
        db.read("RETURN 1")  # forbindelse OK
        from neo4j import GraphDatabase
        d = GraphDatabase.driver(config.NEO4J_URI, auth=(config.NEO4J_USER, config.NEO4J_PASSWORD))
        with d.session() as s:
            s.run("MERGE (a:Afgoerelse {id: 'test-afg-1'}) SET a.jnr = ['99/99999'], a.dato = date('2021-05-05'), "
                  "a.titel = 'Testafgørelse', a.url = 'https://x/test', a.aar = 2021").consume()
            s.run("MERGE (a:Afgoerelse {id: 'test-afg-2'}) SET a.jnr = ['99/99998'], a.dato = date('2023-01-02'), a.titel = 'T2', a.aar = 2023").consume()
            s.run("MERGE (d:Dom {key: 'UFR:U.2099.999H'}) SET d.navn = 'U.2099.999H'").consume()
            s.run("MERGE (t:Tekstafsnit {id: 'test-afg-1#0'}) SET t.afgoerelse_id = 'test-afg-1', t.nr = 0, "
                  "t.sektionstype = 'naevnets_vurdering', t.tekst = $txt "
                  "WITH t MATCH (a:Afgoerelse {id: 'test-afg-1'}) MERGE (t)-[:I_AFGOERELSE]->(a)", txt=KILDE).consume()
        yield d
        with d.session() as s:
            s.run("MATCH (n) WHERE (n:Retsspoergsmaal OR n:Praksislinje OR n:Afgoerelse OR n:Tekstafsnit) AND n.id STARTS WITH 'test-' DETACH DELETE n").consume()
            s.run("MATCH (n:Praksislinje) WHERE n.gruppe_id STARTS WITH 'test-' DETACH DELETE n").consume()
            s.run("MATCH (d:Dom {key: 'UFR:U.2099.999H'}) DETACH DELETE d").consume()
            s.run("MATCH (k:KlagerType) WHERE NOT (k)--() DELETE k").consume()
            s.run("MATCH (m:Meta {key:'praksis'}) WHERE NOT EXISTS { MATCH (:Retsspoergsmaal) } DELETE m").consume()
        d.close()

    def test_load_idempotent_og_erstatter(self, graf):
        from mfkn_graph.praksis import load
        a1 = _an_rec("test-afg-1", n_rs=2, bestemmelser=("miljøbeskyttelsesloven § 33",))
        a1["analyse"]["udfald"] = "Stadfæstelse"
        # Simulerer gammel u-normaliseret bilag-reference (key=None) og UfR-henvisning som gen-normaliseres ved load
        a1["verifikation"][0]["bestemmelser"].append({"raw": "miljøvurderingsloven bilag 6", "key": None, "i_graf": False})
        a1["verifikation"][0]["henvisninger"] = {"jnr": ["99/99998"], "domme": []}
        a1["analyse"]["retsspoergsmaal"][0]["henviser_til"] = ["99/99998", "U 2099.999 H"]
        a1["analyse"]["retsspoergsmaal"][1]["henviser_til"] = []
        a2 = _an_rec("test-afg-2", n_rs=1)
        a2["analyse"]["retsspoergsmaal"][0]["henviser_til"] = []
        a3 = _an_rec("test-findes-ikke", n_rs=1)
        for r in (a1, a2, a3):
            r["analyse"]["praksisaendring"] = {"aendres": r["id"] == "test-afg-2", "begrundelse": "fraviger"}
        linje = {"id": "test-pl-1-1", "titel": "Testlinje", "gaeldende_praksis": "Praksis om støj [test-afg-1#rs1]", "udvikling": None,
                 "styrke": "begyndende", "aktualitet": "usikker", "aktualitet_begrundelse": "Ny lov i 2024",
                 "senest_bekraeftet": "2023-01-02", "lovskift_efter": ["Lov nr. 123 af 2024"],
                 "ledende": ["test-afg-1#rs1"], "stoettende": ["test-afg-2#rs1"], "afvigende": []}
        grp = {"id": "test-pl-1", "status": "ok", "model": "m", "prompt_version": "v", "input_hash": "h123",
               "gruppe": {"navn": "bestemmelse:miljøbeskyttelsesloven § 33", "type": "bestemmelse",
                          "key": "miljøbeskyttelsesloven § 33", "klynge": None}, "linjer": [linje]}
        rett = {"test-pl-1-1": {"id": "test-pl-1-1", "vurdering": "delvis_korrekt", "dato": "2026-04-05",
                                "kilde": "manuel_qa", "begrundelse": "præciseret titel", "input_hash": "h123",
                                "felter": {"titel": "Rettet testlinje"}}}
        an = {"test-afg-1": a1, "test-afg-2": a2, "test-findes-ikke": a3}
        s1 = load.load_praksis(analyser=an, linjer=[grp], rettelser=rett)
        s2 = load.load_praksis(analyser=an, linjer=[grp], rettelser=rett)
        assert s1["retsspoergsmaal"] == 3 and s1["afgoerelser"] == 2 and s1["afgoerelser_ikke_i_graf"] == 1
        assert s1["praksislinjer"] == 1 and s1["baseret_paa"] == 2 and s1["rettelser_anvendt"] == 1
        assert s1["vedroerer_bestemmelse"] == 4  # 3 §-links + 1 re-normaliseret bilag 6
        assert s1["klagertyper"] == 2 and s1["dokumenteret_i"] == 2
        assert s1["citerer_afgoerelse"] == 1 and s1["citerer_dom"] == 1 and s1["henviser_til"] == 2
        assert {k: v for k, v in s1.items() if k != "sekunder"} == {k: v for k, v in s2.items() if k != "sekunder"}
        with graf.session() as s:
            assert s.run("MATCH (r:Retsspoergsmaal) WHERE r.id STARTS WITH 'test-' RETURN count(r) AS n").single()["n"] == 3
            r = s.run("MATCH (r:Retsspoergsmaal {id:'test-afg-1#rs1'})-[:I_AFGOERELSE]->(a) RETURN r, a.analyse_resume AS res, "
                      "a.analyse_udfald AS audf, a.praksisaendring AS pa, size(r.embedding) AS dim").single()
            assert r["res"] and r["audf"] == "Stadfæstelse" and r["pa"] is False and r["dim"] > 100 and r["r"]["citat_verificeret"] is True
            b_keys = {x["k"] for x in s.run("MATCH (:Retsspoergsmaal {id:'test-afg-1#rs1'})-[:VEDROERER]->(b:Bestemmelse) RETURN b.key AS k")}
            assert "miljøvurderingsloven bilag 6" in b_keys
            assert s.run("MATCH (:Afgoerelse {id:'test-afg-1'})-[:KLAGET_AF]->(k:KlagerType) RETURN k.navn AS n").single()["n"] == "nabo"
            assert s.run("MATCH (:Retsspoergsmaal {id:'test-afg-1#rs1'})-[:DOKUMENTERET_I]->(t:Tekstafsnit) RETURN t.id AS id").single()["id"] == "test-afg-1#0"
            assert s.run("MATCH (p:Praksislinje {id:'test-pl-1-1'})-[x:BASERET_PAA]->(r) RETURN x.rolle AS rolle ORDER BY rolle").data() \
                == [{"rolle": "ledende"}, {"rolle": "stoettende"}]
            assert s.run("MATCH (:Retsspoergsmaal {id:'test-afg-1#rs1'})-[:CITERER_AFGOERELSE]->(b:Afgoerelse) RETURN b.id AS id").single()["id"] == "test-afg-2"
            assert s.run("MATCH (p:Praksislinje {id:'test-pl-1-1'}) RETURN p.titel AS t, p.antal_afgoerelser AS n, "
                         "toString(p.periode_fra) AS f, p.input_hash AS h, p.aktualitet AS akt, p.kontrol_status AS ks, "
                         "p.lovskift_efter AS ls").single().data() \
                == {"t": "Rettet testlinje", "n": 2, "f": "2021-05-05", "h": "h123", "akt": "usikker",
                    "ks": "rettet", "ls": []}  # lovskift_efter genberegnes af efterbehandlingen ud fra lovhistorikken
            idx = {r["name"] for r in s.run("SHOW INDEXES YIELD name")}
            assert {"retsspoergsmaal_embedding", "praksislinje_embedding", "retsspoergsmaal_tekst",
                    "praksislinje_tekst", "praksislinje_akt", "praksislinje_kontrol"} <= idx
        # genindlæsning med færre retsspørgsmål erstatter de gamle
        a1b = _an_rec("test-afg-1", n_rs=1)
        load.load_praksis(analyser={"test-afg-1": a1b}, linjer=[], rettelser={})
        with graf.session() as s:
            assert s.run("MATCH (r:Retsspoergsmaal) WHERE r.id STARTS WITH 'test-afg-1' RETURN count(r) AS n").single()["n"] == 1
        # ryd_foraeldede fjerner gamle Praksislinje-noder som ikke længere findes i de aktive grupper
        with graf.session() as s:
            s.run("MERGE (p:Praksislinje {id: 'test-stale-1'}) SET p.gruppe_id = 'test-stale-grp'").consume()
        s_ryd = load.load_praksis(analyser={"test-afg-1": a1b}, linjer=[grp], rettelser=rett, ryd_foraeldede="test-")
        assert s_ryd["praksislinjer_ryddet"] >= 1
        with graf.session() as s:
            assert s.run("MATCH (p:Praksislinje {id: 'test-stale-1'}) RETURN count(p) AS n").single()["n"] == 0

    def test_vaerktoejer_mod_testdata(self, graf):
        from mfkn_graph.praksis import load
        from mfkn_graph.tools import queries as q
        a1 = _an_rec("test-afg-1", n_rs=1)
        a1["analyse"]["udfald"] = "Stadfæstelse"
        linje = {"id": "test-pl-2-1", "titel": "Naboers klageberettigelse ved støj", "gaeldende_praksis": "Naboer er klageberettigede ved væsentlig støj [test-afg-1#rs1]",
                 "udvikling": None, "styrke": "enkeltstaaende", "aktualitet": "usikker",
                 "aktualitet_begrundelse": "Ændret bekendtgørelse", "senest_bekraeftet": "2021-05-05",
                 "lovskift_efter": ["Bek. nr. 500"], "ledende": ["test-afg-1#rs1"], "stoettende": [], "afvigende": []}
        grp = {"id": "test-pl-2", "status": "ok", "model": "m", "prompt_version": "v", "gruppe": {"navn": "x", "type": "bestemmelse",
               "key": "miljøbeskyttelsesloven § 33", "klynge": None}, "linjer": [linje]}
        rett2 = {"test-pl-2-1": {"id": "test-pl-2-1", "vurdering": "korrekt", "dato": "2026-04-06",
                                 "kilde": "manuel_qa", "begrundelse": "verificeret", "felter": {}}}
        load.load_praksis(analyser={"test-afg-1": a1}, linjer=[grp], rettelser=rett2)
        q.clear_cache()
        r = q.praksislinjer(bestemmelse="mbl § 33", tekst="naboer klageberettigelse støj", aktualitet="usikker")
        assert any(x["id"] == "test-pl-2-1" and x["aktualitet"]["aktualitet"] == "usikker"
                   and x["kontrol"]["status"] == "kontrolleret_korrekt" for x in r["resultater"])
        r_tom = q.praksislinjer(bestemmelse="mbl § 33", aktualitet="forladt")
        assert not any(x["id"] == "test-pl-2-1" for x in r_tom["resultater"])
        h = q.hent_praksislinje("test-pl-2-1")
        assert h["ledende"][0]["afgoerelse"]["id"] == "test-afg-1" and h["ledende"][0]["citat"]
        # lovskift_efter genberegnes af efterbehandlingen ud fra lovhistorikken (ikke fra modellens/testens værdi)
        assert h["aktualitet"]["aktualitet"] == "usikker" and "Bek. nr. 500" not in h["aktualitet"].get("lovskift_efter", [])
        assert h["kontrol"]["status"] == "kontrolleret_korrekt"
        s = q.soeg_retsspoergsmaal(tekst="Spørgsmål test-afg-1", kun_verificerede=True, klagertype="nabo")  # testtekst (virker også i en fuld graf)
        assert any(x["id"] == "test-afg-1#rs1" for x in s["resultater"])
        s_plain = q.soeg_retsspoergsmaal(klagertype="nabo")
        assert s_plain["antal_i_alt"] >= 1  # i en fuld graf er der mange naboklager; testudsagnet er fundet ovenfor
        assert q.hent_afgoerelse(id="00000000-0000-0000-0000-000000000000")["resultater"] == []
        an = q._analyse_for("test-afg-1", fuld=True)
        assert an["resume"] and an["udfald"] == "Stadfæstelse" and an["retsspoergsmaal"][0]["citat"] and an["retsspoergsmaal"][0]["bestemmelser"]
        assert an["retsspoergsmaal"][0].get("dokumenteret_i") == ["naevnets_vurdering"]
        assert "citat" not in q._analyse_for("test-afg-1", fuld=False)["retsspoergsmaal"][0]
        assert q._analyse_for("test-afg-2", fuld=True) is None


# ---------------------------------------------------------------------------- tid og lovhistorik

class TestLovhistorik:
    def test_dagaeldende_miljoevurderingsloven(self):
        from mfkn_graph.praksis import lovhistorik as L
        assert L.dagaeldende("miljøvurderingsloven § 3", "2014-07-14") == "smv-loven-2004 § 3"
        assert L.dagaeldende("miljøvurderingsloven § 3", "2017-05-16") == "miljøvurderingsloven § 3"
        assert L.dagaeldende("miljøvurderingsloven § 3", None) == "miljøvurderingsloven § 3"
        assert L.dagaeldende("miljøbeskyttelsesloven § 33", "1999-01-01") == "miljøbeskyttelsesloven § 33"

    def test_dagaeldende_i_teksten_vejer_tungere_end_datoen(self):
        from mfkn_graph.praksis import lovhistorik as L
        raa = "dagældende lov om miljøvurdering af planer og programmer § 3, stk. 1"
        assert L.dagaeldende("miljøvurderingsloven § 3", "2018-01-01", raa) == "smv-loven-2004 § 3"
        assert L.dagaeldende("planloven § 11 g", "2018-01-01", "dagældende planlovs § 11 g") == "dagældende planloven § 11 g"
        assert L.familie_for("dagældende planloven § 11 g").key == "miljoevurdering"

    def test_tidsret_bestemmelser_markerer_og_afkobler(self):
        from mfkn_graph.praksis import lovhistorik as L
        ud = L.tidsret_bestemmelser([{"key": "miljøvurderingsloven § 4", "i_graf": True}], "2010-01-01")
        assert ud == [{"key": "smv-loven-2004 § 4", "i_graf": False, "dagaeldende": True}]

    def test_familier(self):
        from mfkn_graph.praksis import lovhistorik as L
        for k in ("vvm-bekendtgørelsen § 3", "miljøvurderingsloven § 21", "smv-loven-2004 § 3", "planloven § 11 g",
                  "vvm-direktivet art. 4"):
            assert L.familie_for(k).key == "miljoevurdering", k
        assert L.familie_for("planloven § 11") is None
        assert L.familie_for("nmkn-loven § 7").key == L.familie_for("mfkn-loven § 11").key == "klagenaevn"
        assert L.familie_for("miljøbeskyttelsesloven § 33") is None

    def test_lovskift_efter(self):
        from mfkn_graph.praksis import lovhistorik as L
        assert [s.dato for s in L.lovskift_efter("miljoevurdering", "2010-03-01")] == ["2017-05-16", "2021-01-01",
                                                                                        "2025-07-01"]
        assert L.lovskift_efter("miljoevurdering", "2025-08-01") == []
        assert L.lovskift_efter(None, "2020-01-01") == []

    def test_tabellen_er_verificeret_og_sorteret(self):
        from mfkn_graph.praksis import lovhistorik as L
        alle = [*(s for f in L.FAMILIER for s in f.skift), *(s for t in L.RETSAKT_SKIFT.values() for s in t)]
        assert all(s.verificeret and s.kilde.startswith("https://www.retsinformation.dk/eli/") for s in alle)
        for skift in [*(f.skift for f in L.FAMILIER), *L.RETSAKT_SKIFT.values()]:
            assert [s.dato for s in skift] == sorted(s.dato for s in skift)
        assert "5. maj 2004" in L.lovskift("miljoevurdering")[0].tekst

    def test_husdyrgodkendelsesloven_foer_2017(self):
        from mfkn_graph.praksis import lovhistorik as L
        assert L.dagaeldende("husdyrbrugloven § 12", "2012-01-01") == "husdyrgodkendelsesloven § 12"
        assert L.dagaeldende("husdyrbrugloven § 16 a", "2018-01-01") == "husdyrbrugloven § 16 a"
        assert L.familie_for("husdyrgodkendelsesloven § 12").key == "husdyrbrug"
        assert L.familie_for("planloven § 11 h, stk. 2").key == "miljoevurdering"

    def test_skift_for_gruppe_og_advarsler(self):
        from mfkn_graph.praksis import lovhistorik as L
        assert L.skift_for_gruppe("familie", "klagenaevn") == L.lovskift("klagenaevn")
        assert [s.dato for s in L.skift_for_gruppe("bestemmelse", "dagældende planloven § 6 c")][2] == "2017-02-01"
        assert L.skift_for_gruppe("bestemmelse", "forvaltningsloven § 24") == ()
        assert L.skift_for_gruppe("emne", "støj") == ()
        adv = L.aktualitet_advarsler("bestemmelse", "planloven § 35", "2015-03-01", "2026-12-07")
        assert any("2017-02-01" in a for a in adv) and any("10 år" in a for a in adv)
        assert L.aktualitet_advarsler("emne", "støj", "2020-01-01", "2026-12-07") == []
        assert L.aktualitet_advarsler("emne", "støj", "2016-12-06", "2026-12-07")  # over 10 år
        assert L.aktualitet_advarsler("emne", "støj", "2016-12-08", "2026-12-07") == []
        assert L.aktualitet_advarsler("emne", "støj", None) == []


class TestTidTrin2:
    @staticmethod
    def _an(afg, dato, key):
        return {afg: {"afgoerelse": {"dato": dato, "udfald": [], "emner": []}, "analyse": {"retsspoergsmaal": [
            {"spoergsmaal": "Q", "praksisudsagn": "U", "vaegt": "central", "afgoerende_fakta": [],
             "bestemmelser": [key]}]}, "verifikation": [{"citat_verificeret": True, "bestemmelser": [{"key": key}]}]}}

    def test_familiegruppe_kronologisk_paa_tvaers_af_reform(self):
        an = {**self._an("c", "2021-01-01", "miljøvurderingsloven § 21"), **self._an("a", "2005-01-01", "vvm-bekendtgørelsen § 3"),
              **self._an("b", "2012-01-01", "miljøvurderingsloven § 3")}
        g = run.byg_grupper(an, min_udsagn=1)
        assert len(g) == 1 and g[0]["type"] == "familie" and g[0]["key"] == "miljoevurdering"
        assert [u["id"] for u in g[0]["udsagn"]] == ["a#rs1", "b#rs1", "c#rs1"]
        assert "2017-05-16" in run._lovskift_tekst(g[0])
        assert "<lovskift>" in prompts.bygg_bruger_trin2(g[0]["navn"], g[0]["udsagn"], run._lovskift_tekst(g[0]))

    def test_tidsfelter(self):
        an = {**self._an("a", "2005-01-01", "vvm-bekendtgørelsen § 3"), **self._an("b", "2012-06-01", "miljøvurderingsloven § 3"),
              **self._an("c", "2021-01-01", "miljøvurderingsloven § 21")}
        g = run.byg_grupper(an, min_udsagn=1)[0]
        t = run.tidsfelter({"ledende": ["a#rs1"], "stoettende": ["b#rs1"], "afvigende": ["c#rs1"]}, g)
        assert t["periode_fra"] == "2005-01-01" and t["periode_til"] == "2021-01-01"
        assert t["senest_bekraeftet"] == "2012-06-01"
        assert [x[:10] for x in t["lovskift_efter"]] == ["2017-05-16", "2021-01-01", "2025-07-01"]

    def test_trin2_har_egen_version(self):
        assert prompts.PROMPT_VERSION_TRIN2 != prompts.PROMPT_VERSION


class TestRsVektorer:
    def test_embedder_hvert_udsagn_en_gang_og_cacher(self, tmp_path, monkeypatch):
        from mfkn_graph.search import embed as embmod
        kald = []

        def falsk(texts, **kw):
            kald.append(list(texts))
            return [[float(len(t)), 1.0] for t in texts]

        monkeypatch.setattr(run.config, "DATA_DIR", tmp_path)
        monkeypatch.setattr(embmod, "embed_passages", falsk)
        v = run._rs_vektorer({"a#rs1": "abc", "b#rs1": "abcd", "c#rs1": "abc"})
        assert sorted(kald[0]) == ["abc", "abcd"]  # samme tekst embeddes én gang
        assert list(v["a#rs1"]) == [3.0, 1.0] and list(v["b#rs1"]) == [4.0, 1.0]
        run._rs_vektorer({"a#rs1": "abc", "d#rs1": "x"})
        assert kald[1] == ["x"]  # resten kommer fra disk-cachen


def test_arkiver_foraeldede_gruppefiler(miljoe):
    from mfkn_graph.praksis import llm
    for gid in ("pl-a", "pl-b"):
        llm.skriv_json(run.gruppe_fil(gid), {"id": gid, "status": "ok", "linjer": []})
    assert run.arkiver_foraeldede([{"id": "pl-a"}], out=lambda *_: None) == ["pl-b"]
    assert [r["id"] for r in run.laes_praksislinjer()] == ["pl-a"]
    assert (llm.llm_dir("arkiv", "praksislinjer-foraeldet", "pl-b.json")).exists()
