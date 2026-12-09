# Design: MFKN-praksisværktøj (MCP-server over grafen)

Status: v1 · Dato: 2026-12-04 · Bygger på [DESIGN.md](DESIGN.md)

## 1. Formål

Et værktøj, hvor en rådgiver (MKV, screening, miljøgodkendelse, EDD) kan stille spørgsmål på
dansk i Claude Desktop / Claude Code og få svar **forankret i konkrete afgørelser med links**:

- "Find praksis for screening af solcelleparker tæt på Natura 2000, hvor kommunens afgørelse blev ophævet."
- "Hvordan har nævnet anvendt miljøbeskyttelseslovens § 24 a siden 2020?"
- "Find sager der ligner: biogasanlæg, lugtgener, nabo klager over § 33-godkendelse."
- "Hvor ofte får klager medhold mod Aarhus Kommune i støjsager?"

Claude er brugerfladen; vi leverer en **MCP-server med faste, domænespecifikke værktøjer**
(ikke fri Cypher), så svarene bliver reproducerbare og kildebelagte.

## 2. Arkitektur

```
Claude Desktop / Claude Code
        │  MCP (stdio)
        ▼
mfkn-graph-mcp  (src/mfkn_graph/mcp_server.py — tynd wrapper, FastMCP)
        │
        ▼
src/mfkn_graph/tools/       (ren Python; testbar uden MCP)
  db.py        – read-only Neo4j-session (default_access_mode=READ), forbindelse fra config
  queries.py   – domænefunktioner (§3), returnerer JSON-venlige dicts
  format.py    – fælles formattering: korte afgørelsesobjekter med url, dato, titel, udfald
        │
        ▼
src/mfkn_graph/search/
  chunking.py  – Afgørelse → Tekstafsnit (sektionsopdelt, sektionstype)
  embed.py     – fastembed-model (lokal ONNX, ingen API-nøgle) + `mfkn-graph embed`
  semantic.py  – semantic(query, k, filtre) via Neo4j-vektorindeks
        │
        ▼
Neo4j (eksisterende graf + (:Tekstafsnit) med vektorindeks)
```

## 3. MCP-værktøjer (v1)

Alle returnerer kompakte JSON-strukturer. Hver afgørelse repræsenteres ens (`format.afg_kort`):
`{id, jnr, dato, titel, udfald[], paaklaget_myndighed[], lovomraader[], url}`.
Lister er begrænset (default `limit=10`, max 50) og sorteret efter relevans eller dato.

| Værktøj | Parametre | Beskrivelse |
|---|---|---|
| `soeg_afgoerelser` | `tekst?, lovomraade?, emne?, udfald?, myndighed?, kommune?, klagertype?, fra_dato?, til_dato?, limit` | Fuldtekst (`afg_tekst`) kombineret med graffiltre. Uden `tekst`: nyeste først. |
| `lignende_sager` | `beskrivelse, lovomraade?, emne?, udfald?, myndighed?, fra_dato?, til_dato?, kun_naevnets_vurdering=false, limit` | Hybrid (semantisk + fuldtekst) søgning i tekstafsnit; aggregeres pr. afgørelse; returnerer bedste afsnit som uddrag. |
| `hent_afgoerelse` | `id \| jnr, med_tekst=false, afsnit?` | Fuld metadata: hjemmel, påklagede (myndighed, dato, emne), udfald, emner, områder, kommuner, citerede domme, udgaver, citationer ind/ud, sektionsoversigt. `med_tekst` / `afsnit` giver selve teksten (evt. kun én sektion, fx "Nævnets bemærkninger"). |
| `praksis_for_bestemmelse` | `bestemmelse` (fritekst, fx "mbl § 24 a", "miljøvurderingslovens § 21"), `som_hjemmel=false, fra_dato?, limit` | Normaliserer via `extract.laws.normalize_retsakt`; returnerer antal pr. år, udfaldsfordeling, nyeste/mest citerede afgørelser og evt. `AFLOEST_AF`-note. |
| `relaterede_afgoerelser` | `id \| jnr` | Citerer / citeres af / deler hjemmel og emne (top-n efter overlap). |
| `praksis_for_omraade` | `omraade` (fx "Natura 2000 nr. 162", "H143", "vandområde 206", navn) | Afgørelser vedr. området (inkl. tilknyttede delområder via `DEL_AF_OMRAADE`). |
| `statistik` | `dimension` ∈ {udfald, myndighedstype, myndighed, emne, lovomraade, aar, klagertype}, filtre som `soeg_afgoerelser` | Optællinger + `medhold_for_klager`-andel på realitetssager. |
| `vokabular` | `type` ∈ {lovomraader, emner, udfald, myndighedstyper, retsakter, klagertyper} | Gyldige filterværdier (så Claude ikke gætter), med TTL-cache (5 min). |
| `citerede_domme` | `dom?` (fx "C-461/13"), `limit` | Uden argument: mest citerede domme; med: afgørelser der citerer dommen. |

Serverens `instructions` fortæller Claude: start med `vokabular` ved tvivl om filterværdier;
brug `lignende_sager` til "sager der ligner"; **citér altid afgørelser med jnr, dato og url**;
læs relevante sektioner med `hent_afgoerelse(afsnit=...)` før juridiske konklusioner; gør
opmærksom på at metadata er regex-udtrukket og kan indeholde fejl.

Sikkerhed: kun læsning (READ-sessioner, parametriserede queries, ingen fri Cypher).

## 4. Semantisk søgning

- **Chunking**: pr. afgørelse ud fra `parse_body` → sektioner afgrænset af overskrifter; lange
  sektioner splittes i ~1.500-tegns stykker med overlap på afsnitsgrænser. Gamle afgørelser uden
  overskrifter chunkes rent på længde.
- **Sektionstype** (fra overskrift, regex): `afgoerelse` (indledningen), `klagen`, `sagens_oplysninger`,
  `bemaerkninger` (parternes), `naevnets_vurdering` ("Miljø- og Fødevareklagenævnets bemærkninger og
  begrundelse", "Nævnets vurdering", …), `retsgrundlag`, `andet`.
- **Node**: `(:Tekstafsnit {id: "<afg-id>#<nr>", afgoerelse_id, nr, overskrift, sektionstype, tekst, embedding})`
  `-[:I_AFGOERELSE]->(:Afgoerelse)`. Vektorindeks `tekstafsnit_embedding` (cosine).
- **Model**: `fastembed` lokal ONNX-model (kører på CPU, Windows/Mac/Linux, ingen nøgle). Valg
  mellem `paraphrase-multilingual-mpnet-base-v2` (768), `multilingual-e5-large` (1024) og
  `paraphrase-multilingual-MiniLM-L12-v2` (384) afgøres af en lille dansk retrieval-test og
  tidsforbrug (fuld indeksering ≤ ~30 min på en bærbar CPU). Model-navn gemmes i grafen
  (`(:Meta {key:'embedding'})`) så forespørgsler bruger samme model.
- `mfkn-graph embed` (inkrementel: kun afgørelser uden Tekstafsnit) og `mfkn-graph all` kører den til sidst.

## 5. Kvalitet

- Enhedstests for chunking og formattering (uden Neo4j).
- Integrationstests for alle værktøjsfunktioner mod den **fulde, loadede graf** (read-only; skippes
  uden `MFKN_TEST_GRAPH=1`).
- **Evalueringssæt** `eval/sporgsmaal.yaml`: 20-30 realistiske spørgsmål med forventede afgørelser
  (jnr), kørt mod værktøjsfunktionerne (`mfkn-graph eval`) → recall@10 pr. værktøj. Bruges til at
  vælge embeddingmodel og justere søgning.

## 6. Installation (bruger)

`pip install -e .` installerer `mfkn-graph-mcp`. Claude Desktop-konfiguration
(`claude_desktop_config.json`), Windows-eksempel:

```json
{"mcpServers": {"mfkn-praksis": {
  "command": "C:\\Users\\<bruger>\\MFKN\\.venv\\Scripts\\mfkn-graph-mcp.exe",
  "env": {"NEO4J_URI": "neo4j://localhost:7687", "NEO4J_USER": "neo4j", "NEO4J_PASSWORD": "mfknmfkn"}}}}
```

Claude Code: `claude mcp add mfkn-praksis -- <sti>/mfkn-graph-mcp`.

## 7. Byggeplan

| Fase | Opgave | Ejer |
|---|---|---|
| A | `search/` (chunking, sektionstyper, embed, semantic), modelvalg, `embed`-kommando, embed fuldt korpus | Sonnet-agent 1 |
| B | `tools/` (db, queries, format), `mcp_server.py`, entrypoint, tests mod fuld graf | Sonnet-agent 2 |
| C | Evalueringssæt + `mfkn-graph eval`, justering, README/Claude-konfiguration, ny dump | Sonnet-agent 3 / hovedagent |
