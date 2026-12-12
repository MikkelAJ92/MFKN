"""Fælles konstanter og stier."""
from __future__ import annotations

import os
from pathlib import Path

BASE_URL = "https://mfkn.naevneneshus.dk"
API_URL = BASE_URL + "/api"
RULING_URL = BASE_URL + "/afgoerelse/{id}"
USER_AGENT = "mfkn-graph/0.1 (+https://github.com/MikkelAJ92/MFKN)"

# Lovområder i scope (portal-id -> portalens navn). Udvidelser i bølger: se docs/UDVIDELSE.md.
LOVOMRAADER: dict[str, str] = {
    "87a6b34d-e6de-4ab9-b787-7884b4ccbd4d": "Havmiljøloven",
    "b87c174f-b78f-4a71-8344-f9049566f3fb": "Miljøbeskyttelsesloven",
    "36c77223-f646-4aee-823a-095f84e979d6": "Miljøvurdering af konkrete projekter",
    "8aff4a0d-edca-4ec5-848a-50b5ca224938": "Miljøvurdering af planer og programmer",
    # bølge 1 (2026-12)
    "15439758-bad4-442a-8b00-dfc9a94f62e3": "Jordforureningsloven",
    "5082bcee-b3ce-4a75-b615-0b76c7dc4bed": "Vandforsyningsloven",
    "65a6d80e-f89c-4575-9147-4aa8f50344be": "NBL - beskyttede naturtyper",
    "462d19b0-c662-44ab-ae52-5826e3cc7b7b": "Miljømålsloven og vandplanlægningsloven",
}
#: Lovområder tilføjet i seneste bølge (bruges til målrettet pilot: analyse --pilot N --lovomraade ...)
BOELGE_1: tuple[str, ...] = (
    "Jordforureningsloven", "Vandforsyningsloven", "NBL - beskyttede naturtyper",
    "Miljømålsloven og vandplanlægningsloven",
)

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

# --- Praksistolkning (praksis/): Claude API ---------------------------------------------------------------
LLM_DIR = DATA_DIR / "llm"
# base_url sættes ALTID eksplicit, så et fremmed ANTHROPIC_BASE_URL i miljøet aldrig bruges.
ANTHROPIC_BASE_URL = os.environ.get("MFKN_ANTHROPIC_BASE_URL", "https://api.anthropic.com")
PRAKSIS_MODEL = os.environ.get("MFKN_PRAKSIS_MODEL", "claude-opus-5-5")
# USD pr. million tokens (input, output) til standardpris; batch = BATCH_RABAT * pris
LLM_PRISER: dict[str, tuple[float, float]] = {
    "claude-opus-5-5": (4.0, 20.0),
    "claude-sonnet-5-5": (2.0, 10.0),
    "claude-haiku-5-5": (0.10, 0.50),
}
BATCH_RABAT = 0.5
# Antaget outputforbrug (inkl. thinking) til omkostningsestimater
OUTPUT_TOKENS_PR_AFGOERELSE = int(os.environ.get("MFKN_OUTPUT_TOKENS_PR_AFGOERELSE", "2500"))
OUTPUT_TOKENS_PR_PRAKSISGRUPPE = int(os.environ.get("MFKN_OUTPUT_TOKENS_PR_PRAKSISGRUPPE", "6000"))
# Lokalt skøn når count_tokens ikke kan kaldes (dansk tekst ≈ 3,3 tegn pr. token)
CHARS_PER_TOKEN = 3.3
ANALYSE_MAX_TOKENS = int(os.environ.get("MFKN_ANALYSE_MAX_TOKENS", "16000"))
PRAKSISLINJER_MAX_TOKENS = int(os.environ.get("MFKN_PRAKSISLINJER_MAX_TOKENS", "32000"))
BATCH_MAX_REQUESTS = 10_000
