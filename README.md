# MFKN-graf

Grafdatabase (Neo4j) over Miljø- og Fødevareklagenævnets afgørelser fra
<https://mfkn.naevneneshus.dk> inden for **Havmiljøloven**, **Miljøbeskyttelsesloven**,
**Miljøvurdering af konkrete projekter** og **Miljøvurdering af planer og programmer**
(ca. 3.800 afgørelser, 1994 → i dag) samt, fra bølge 1 (dec. 2026), **Jordforureningsloven**,
**Vandforsyningsloven**, **NBL – beskyttede naturtyper** og **Miljømålsloven og vandplanlægningsloven**.
Udvidelsesplan og køreplan: [docs/UDVIDELSE.md](docs/UDVIDELSE.md).

Design og datamodel: [docs/DESIGN.md](docs/DESIGN.md).

**Brug grafen fra Claude:** se [docs/MCP_SETUP.md](docs/MCP_SETUP.md) – opsætning af MCP-værktøjet
`mfkn-praksis` i Claude Desktop / Claude Code (design: [docs/TOOL_DESIGN.md](docs/TOOL_DESIGN.md)).

## Hurtig start (Windows PowerShell)

Kræver Git, Python ≥ 3.11 og enten Docker Desktop eller Neo4j Desktop.

```powershell
cd $HOME
git clone https://github.com/MikkelAJ92/MFKN.git
cd MFKN
docker compose up -d                 # eller: start en lokal Neo4j 5-database i Neo4j Desktop med password mfknmfkn
python -m venv .venv
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
.\.venv\Scripts\Activate.ps1
pip install -e .
mfkn-graph all                       # hent → udtræk → load (ca. 5 min)
```

Åbn derefter <http://localhost:7474> (eller <https://browser.neo4j.io>) med
Connect URL `neo4j://localhost:7687`, bruger `neo4j`, password `mfknmfkn`.

macOS/Linux: samme trin, men `source .venv/bin/activate`.

## Kommandoer

| Kommando | Hvad |
|---|---|
| `mfkn-graph scrape [--full]` | Henter afgørelser til `data/raw/` (inkrementelt; `--full` henter alt) |
| `mfkn-graph extract` | `data/raw/` → `data/extracted/` (udtræk efter datakontrakten i `models.py`) |
| `mfkn-graph stats` | Dækningsrapport: hvor stor en andel fik hjemmel, udfald, myndighed … |
| `mfkn-graph load [--reset]` | Loader i Neo4j (idempotent `MERGE`, bevarer embeddings og praksislag; `--reset` sletter alt først) |
| `mfkn-graph lovomraader` | Alle portalens lovområder med antal afgørelser og overlap med scope (til udvidelse, se [docs/UDVIDELSE.md](docs/UDVIDELSE.md)) |
| `mfkn-graph export-csv` | CSV-filer til `neo4j-admin database import` |
| `mfkn-graph all [--full]` | scrape + extract + load + embed |

Forbindelse styres af `NEO4J_URI`, `NEO4J_USER`, `NEO4J_PASSWORD`, `NEO4J_DATABASE`
(eller `--uri/--user/--password/--database`).

## Grafen

```
(Afgoerelse)-[:I_LOVOMRAADE]->(Lovomraade)-[:HOVEDRETSAKT]->(Retsakt)
(Afgoerelse)-[:HAR_HJEMMEL|HENVISER_TIL]->(Bestemmelse)-[:DEL_AF]->(Retsakt)
(Afgoerelse)-[:ANVENDER_UDGAVE]->(RetsaktUdgave)-[:UDGAVE_AF]->(Retsakt)
(Retsakt)-[:AFLOEST_AF]->(Retsakt)
(Afgoerelse)-[:PAAKLAGET_AFGOERELSE_FRA]->(Myndighed)-[:ER_KOMMUNE]->(Kommune)
(Afgoerelse)-[:HAR_UDFALD]->(Udfald)          (Afgoerelse)-[:HAR_EMNE]->(Emne)
(Afgoerelse)-[:CITERER_DOM]->(Dom)            (Afgoerelse)-[:VEDROERER_OMRAADE]->(Omraade)-[:DEL_AF_OMRAADE]->(Omraade)
(Afgoerelse)-[:CITERER_AFGOERELSE]->(Afgoerelse | ReferenceAfgoerelse)
(Afgoerelse)-[:I_KOMMUNE]->(Kommune)          (Afgoerelse)-[:KLAGET_AF]->(KlagerType)
(Tekstafsnit)-[:I_AFGOERELSE]->(Afgoerelse)
(Retsspoergsmaal)-[:I_AFGOERELSE]->(Afgoerelse)
(Retsspoergsmaal)-[:DOKUMENTERET_I]->(Tekstafsnit)
(Retsspoergsmaal)-[:VEDROERER]->(Bestemmelse)
(Retsspoergsmaal)-[:CITERER_AFGOERELSE]->(Afgoerelse | ReferenceAfgoerelse)
(Retsspoergsmaal)-[:CITERER_DOM]->(Dom)
(Praksislinje)-[:BASERET_PAA {rolle}]->(Retsspoergsmaal)
(Praksislinje)-[:VEDROERER]->(Bestemmelse | Emne)
```

Fuldtekstindeks `afg_tekst` (dansk analyzer) på titel, resumé og tekst.
Eksempelforespørgsler ligger i [`queries/`](queries/), fx:

```cypher
// Andel afgørelser med medhold til klager pr. type påklaget myndighed
MATCH (a:Afgoerelse)-[:PAAKLAGET_AFGOERELSE_FRA]->(m:Myndighed), (a)-[:HAR_UDFALD]->(u:Udfald)
WHERE u.medhold_for_klager IS NOT NULL
RETURN m.type, count(*) AS n,
       round(100.0 * sum(CASE WHEN u.medhold_for_klager THEN 1 ELSE 0 END) / count(*)) AS pct_medhold
ORDER BY n DESC
```

## Status (v1, regex-baseret udtræk)

Første fulde kørsel: 3.809 afgørelser → ca. 9.700 noder og 99.000 relationer.
Dækning (andel afgørelser med feltet udfyldt, afgørelser fra 2016 →): udfald 99 %,
påklaget myndighed 95 %, hjemmel 92 %, kommune 93 %, emne 99 %. Ældre
"Naturklagenævnet orienterer"-resuméer er fri prosa og har lavere dækning. Se `mfkn-graph stats`.

Kendte begrænsninger: §-henvisninger uden lovnavn arver seneste nævnte lov i afsnittet;
emner er keyword-baserede; nedlagte (før 2007) kommuner kobles ikke til `Kommune`.

## Praksistolkning (LLM)

Ud over regex-metadata kan grafen udvides med *hvad nævnet siger*: retsspørgsmål, praksisudsagn med ordrette citater og
syntetiserede praksislinjer (se [docs/PRAKSIS_DESIGN.md](docs/PRAKSIS_DESIGN.md)). Det kræver Claude API-adgang (`ant auth login`,
`ANTHROPIC_API_KEY` eller `MFKN_ANTHROPIC_API_KEY`) og koster penge; alle kommandoer viser først et estimat og kræver `--yes`.

```
mfkn-graph analyse --pilot 40 [--yes]     # trin 1 (Message Batches); uden --yes kun estimat
mfkn-graph analyse --pilot 40 --lovomraade boelge-1   # pilot kun på de nye lovområder
mfkn-graph gennemgang                      # HTML-ark til fagperson: data/llm/gennemgang.html
mfkn-graph analyse --alle --yes            # fuld kørsel
mfkn-graph praksislinjer --yes             # trin 2
mfkn-graph load-praksis                    # → Neo4j (ingen API-kald); nye MCP-værktøjer: praksislinjer, hent_praksislinje, soeg_retsspoergsmaal
```

Detaljer, omkostninger og gennemgangsprocessen: [docs/PRAKSIS_KOERSEL.md](docs/PRAKSIS_KOERSEL.md).

## Udvikling

```bash
pip install -e '.[dev]'
pytest                                   # enhedstests (ingen netværk/Neo4j)
MFKN_TEST_NEO4J=1 pytest -m neo4j        # integrationstests – SLETTER databasen, brug en test-instans
```
