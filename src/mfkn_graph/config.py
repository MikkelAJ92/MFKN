"""Fælles konstanter og stier."""
from __future__ import annotations

import os
from pathlib import Path

BASE_URL = "https://mfkn.naevneneshus.dk"
API_URL = BASE_URL + "/api"
RULING_URL = BASE_URL + "/afgoerelse/{id}"
USER_AGENT = "mfkn-graph/0.1 (+https://github.com/MikkelAJ92/MFKN)"

# De fire lovområder i scope (portal-id -> portalens navn)
LOVOMRAADER: dict[str, str] = {
    "87a6b34d-e6de-4ab9-b787-7884b4ccbd4d": "Havmiljøloven",
    "b87c174f-b78f-4a71-8344-f9049566f3fb": "Miljøbeskyttelsesloven",
    "36c77223-f646-4aee-823a-095f84e979d6": "Miljøvurdering af konkrete projekter",
    "8aff4a0d-edca-4ec5-848a-50b5ca224938": "Miljøvurdering af planer og programmer",
}

DATA_DIR = Path(os.environ.get("MFKN_DATA_DIR", Path(__file__).resolve().parents[2] / "data"))
RAW_DIR = DATA_DIR / "raw"
EXTRACTED_DIR = DATA_DIR / "extracted"
CSV_DIR = DATA_DIR / "csv"

NEO4J_URI = os.environ.get("NEO4J_URI", "bolt://localhost:7687")
NEO4J_USER = os.environ.get("NEO4J_USER", "neo4j")
NEO4J_PASSWORD = os.environ.get("NEO4J_PASSWORD", "mfknmfkn")
NEO4J_DATABASE = os.environ.get("NEO4J_DATABASE", "neo4j")

METODE = "regex/v1"
SCHEMA_VERSION = 1

# Semantisk søgning (search/): lokal fastembed-model (ONNX, CPU). Valget er begrundet i docs/EMBEDDING_EVAL.md.
EMBEDDING_MODEL = os.environ.get("MFKN_EMBEDDING_MODEL", "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2")
# Maks. antal tokens pr. tekststykke (afkorter ellers modellens default; 0 = modellens eget loft)
EMBEDDING_MAX_LENGTH = int(os.environ.get("MFKN_EMBEDDING_MAX_LENGTH", "128"))
