from mfkn_graph import config, pipeline
from mfkn_graph.extract.law_vocab import LOVOMRAADE_HOVEDRETSAKT


def test_scope_har_portal_id_og_hovedretsakt():
    for lid, navn in config.LOVOMRAADER.items():
        assert pipeline.ALLE_LOVOMRAADER[navn] == lid, navn
        assert navn in LOVOMRAADE_HOVEDRETSAKT, navn


def test_boelge_1_i_scope():
    assert set(config.BOELGE_1) <= set(config.LOVOMRAADER.values())
    assert len(config.LOVOMRAADER) == 8
