# MFKN-graf

Grafdatabase (Neo4j) over Miljø- og Fødevareklagenævnets afgørelser fra
<https://mfkn.naevneneshus.dk> inden for **Havmiljøloven**, **Miljøbeskyttelsesloven**,
**Miljøvurdering af konkrete projekter** og **Miljøvurdering af planer og programmer**
(ca. 3.800 afgørelser, 1994 → i dag).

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
| `mfkn-graph load [--keep]` | Loader i Neo4j. **Sletter eksisterende graf** medmindre `--keep` |
| `mfkn-graph export-csv` | CSV-filer til `neo4j-admin database import` |
| `mfkn-graph all [--full]` | scrape + extract + load |
| `mfkn-graph viewer [--zip]` | Eksporterer grafen til en statisk viewer (`data/viewer/`) og åbner den i browseren; se nedenfor |

Forbindelse styres af `NEO4J_URI`, `NEO4J_USER`, `NEO4J_PASSWORD`, `NEO4J_DATABASE`
(eller `--uri/--user/--password/--database`).

## Grafen

```
(Afgoerelse)-[:I_LOVOMRAADE]->(Lovomraade)
(Afgoerelse)-[:HAR_HJEMMEL|HENVISER_TIL]->(Bestemmelse)-[:DEL_AF]->(Retsakt)
(Afgoerelse)-[:ANVENDER_UDGAVE]->(RetsaktUdgave)-[:UDGAVE_AF]->(Retsakt)
(Afgoerelse)-[:PAAKLAGET_AFGOERELSE_FRA]->(Myndighed)-[:ER_KOMMUNE]->(Kommune)
(Afgoerelse)-[:HAR_UDFALD]->(Udfald)          (Afgoerelse)-[:HAR_EMNE]->(Emne)
(Afgoerelse)-[:CITERER_DOM]->(Dom)            (Afgoerelse)-[:VEDROERER_OMRAADE]->(Omraade)
(Afgoerelse)-[:CITERER_AFGOERELSE]->(Afgoerelse | ReferenceAfgoerelse)
(Afgoerelse)-[:I_KOMMUNE]->(Kommune)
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
mfkn-graph gennemgang                      # HTML-ark til fagperson: data/llm/gennemgang.html
mfkn-graph analyse --alle --yes            # fuld kørsel
mfkn-graph praksislinjer --yes             # trin 2
mfkn-graph load-praksis                    # → Neo4j (ingen API-kald); nye MCP-værktøjer: praksislinjer, hent_praksislinje, soeg_retsspoergsmaal
```

Detaljer, omkostninger og gennemgangsprocessen: [docs/PRAKSIS_KOERSEL.md](docs/PRAKSIS_KOERSEL.md).

## Viewer (uden Neo4j)

`mfkn-graph viewer` eksporterer grafen til en statisk side i `data/viewer/` (ca. 47 MB) og åbner den på
http://127.0.0.1:8765/. Siden kræver hverken Neo4j, Python eller internet: den kan også åbnes direkte ved at
dobbeltklikke på `index.html`, så kolleger kan få en zip (`mfkn-graph viewer --zip`) eller et delt link.

- **Afgørelse:** henvisninger som tidslinje (tidligere sager, den henviser til, og senere sager, der henviser til den,
  farvet efter sammenhæng), principiel-markering, resumé, retsspørgsmål med citater, praksislinjer og bestemmelser.
- **Praksislinje:** gældende praksis med henvisninger til afgørelserne, tidslinje over ledende/støttende/afvigende
  afgørelser med lovskift, aktualitet og advarsler, overlappende linjer.
- **Bestemmelse:** afgørelser pr. år med lovskift, praksislinjer og afgørelser.
- Søgning på journalnummer, titel, praksislinje og bestemmelse (forkortelser som `mbl § 42` virker). Selve
  afgørelsesteksten er ikke med; siden linker til afgørelsen på mfkn.naevneneshus.dk.
- **Spørg med dokument** (kun når siden er publiceret som Claude-artifact): upload en rapport (PDF, Word eller tekst,
  eller indsæt teksten) og spørg Claude. Claude udtrækker bestemmelser og søgeord, siden søger lokalt i
  `data/fuldtekst.js` (BM25), og Claude kan slå praksislinjer, afgørelser, bestemmelser og dokumentet op med
  værktøjer. Henvisninger vises som links og kontrolleres mod datasættet. Dokumentet læses i browseren
  (`dokumentlaeser.js`, ingen eksterne biblioteker) og sendes kun til Claude på brugerens egen konto.

`--ingen-eksport` viser en eksisterende eksport uden Neo4j; `--kun-eksport --ud MAPPE` skriver siden uden at starte serveren.

## Udvikling

```bash
pip install -e '.[dev]'
pytest                                   # enhedstests (ingen netværk/Neo4j)
MFKN_TEST_NEO4J=1 pytest -m neo4j        # integrationstests – SLETTER databasen, brug en test-instans
```
