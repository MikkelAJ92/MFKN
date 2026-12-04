import json
from pathlib import Path

import pytest

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture(scope="session")
def sample_rulings() -> list[dict]:
    """13 rigtige rå API-objekter (publications) på tværs af lovområder og årtier."""
    return json.loads((FIXTURES / "sample_rulings.json").read_text(encoding="utf-8"))


@pytest.fixture(scope="session")
def ruling_by_jnr(sample_rulings):
    out = {}
    for r in sample_rulings:
        for j in r.get("jnr") or []:
            out[j] = r
    return out
