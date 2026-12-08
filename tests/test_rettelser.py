from mfkn_graph.praksis import rettelser as R

A = "11111111-2222-3333-4444-555555555555#rs1"
B = "66666666-7777-8888-9999-000000000000#rs2"


def _grupper():
    return [{"linjer": [{"id": "pl-x-1", "titel": "T", "gaeldende_praksis": f"Regel [{A}]", "styrke": "fast_praksis",
                         "ledende": [A], "stoettende": [], "afvigende": []},
                        {"id": "pl-x-2", "titel": "U", "gaeldende_praksis": "…", "styrke": "fast_praksis",
                         "ledende": [B], "stoettende": [], "afvigende": []}]}]


def test_anvend_retter_og_markerer():
    g = _grupper()
    st = R.anvend(g, [
        {"id": "pl-x-1", "vurdering": "delvist", "dato": "2026-12-08", "begrundelse": "kun én sag",
         "felter": {"styrke": "enkeltstaaende", "gaeldende_praksis": f"Ny regel [{A}]"}},
        {"id": "pl-x-2", "vurdering": "korrekt", "felter": {}},
        {"id": "pl-findes-ikke", "vurdering": "korrekt"},
    ])
    l1, l2 = g[0]["linjer"]
    assert l1["styrke"] == "enkeltstaaende" and l1["gaeldende_praksis"].startswith("Ny regel")
    assert l1["qa"]["rettet"] == ["gaeldende_praksis", "styrke"]
    assert l2["qa"]["vurdering"] == "korrekt" and l2["qa"]["rettet"] == []
    assert st == {"kontrolleret": 2, "rettet": 1, "afvist": 0, "ukendt_linje": 1, "foraeldet": 0}


def test_anvend_afviser_fremmede_henvisninger_og_ugyldige_vaerdier():
    g = _grupper()
    st = R.anvend(g, [
        {"id": "pl-x-1", "vurdering": "delvist", "felter": {"gaeldende_praksis": f"Regel [{B}]"}},
        {"id": "pl-x-2", "vurdering": "delvist", "felter": {"styrke": "meget_fast"}},
    ])
    assert st["afvist"] == 2
    assert g[0]["linjer"][0]["gaeldende_praksis"] == f"Regel [{A}]" and "qa" not in g[0]["linjer"][0]


def test_anvend_springer_over_naar_gruppen_er_lavet_om():
    g = _grupper()
    g[0]["input_hash"] = "ny"
    st = R.anvend(g, [{"id": "pl-x-1", "vurdering": "delvist", "input_hash": "gammel", "felter": {"styrke": "begyndende"}}])
    assert st["foraeldet"] == 1 and g[0]["linjer"][0]["styrke"] == "fast_praksis"
