# Design: MFKN-praksisværktøj (MCP-server over grafen)

Status: v2 · Dato: 2026-12-09 (v1: 2026-12-04) · Bygger på [DESIGN.md](DESIGN.md) og [PRAKSIS_DESIGN.md](PRAKSIS_DESIGN.md)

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

## 3. MCP-værktøjer (v2)

Alle returnerer kompakte JSON-strukturer. Hver afgørelse repræsenteres ens (`format.afg_kort`):
`{id, jnr, dato, titel, udfald[], paaklaget_myndighed[], lovomraader[], url}`.
Lister er begrænset (default `limit=10`, max 50) og sorteret efter relevans eller dato. Mangler et resultat, forklarer
`bemaerkning` hvorfor og foreslår næste skridt.

**Afgørelser (regex-metadata og tekst)**

| Værktøj | Parametre | Beskrivelse |
|---|---|---|
| `soeg_afgoerelser` | `tekst?, lovomraade?, emne?, udfald?, myndighed?, kommune?, klagertype?, fra_dato?, til_dato?, limit` | Fuldtekst (`afg_tekst`) kombineret med graffiltre. Uden `tekst`: nyeste først. |
| `lignende_sager` | `beskrivelse, lovomraade?, emne?, udfald?, myndighed?, fra_dato?, til_dato?, kun_naevnets_vurdering=false, limit` | Hybrid (semantisk + fuldtekst) søgning i tekstafsnit; aggregeres pr. afgørelse; returnerer bedste afsnit som uddrag. |
| `hent_afgoerelse` | `id \| jnr, med_tekst=false, afsnit?, max_tegn=9000, fra_tegn=0, analyse='kort'` | Metadata (hjemmel, påklagede, udfald, emner, områder, kommuner, domme, udgaver, citationer ind/ud, sektionsoversigt), analysen (`kort`: resumé, retsspørgsmål og praksisudsagn; `fuld`: også svar, afgørende fakta og citater; `ingen`), de praksislinjer afgørelsen indgår i (højst 6, med rolle og kontrolstatus; `praksislinjer_i_alt` hvis flere) og evt. teksten. Lange tekster læses i dele: `tekstdel.naeste_fra_tegn` → næste kald med `fra_tegn`. Standardvisningen uden tekst er ca. 10-12.000 tegn. |
| `praksis_for_bestemmelse` | `bestemmelse` (fritekst, fx "mbl § 24 a"), `som_hjemmel=false, fra_dato?, til_dato?, emne?, myndighed?, limit` | Antal pr. år, udfaldsfordeling, nyeste/mest citerede afgørelser. |
| `relaterede_afgoerelser` | `id \| jnr, limit` | Citerer / citeres af / deler hjemmel, emne, område og domme (vægtet overlap) og `ligner_i_indhold`: semantisk lighed (middelvektor af afgørelsens tekstafsnit og retsspørgsmål mod vektorindeksene, gennemsnit af de to kilder, med `score`). |
| `praksis_for_omraade` | `omraade` (fx "Natura 2000 nr. 162", "H143", "vandområde 206", navn) | Afgørelser vedr. området (inkl. tilknyttede delområder via `DEL_AF_OMRAADE`). |
| `statistik` | `dimension` ∈ {udfald, myndighedstype, myndighed, emne, lovomraade, aar, klagertype}, filtre som `soeg_afgoerelser` | Optællinger + `medhold_for_klager`-andel på realitetssager. |
| `vokabular` | `type` ∈ {lovomraader, emner, udfald, myndighedstyper, retsakter, klagertyper} | Gyldige filterværdier (så Claude ikke gætter), med TTL-cache (5 min). |
| `citerede_domme` | `dom?` (fx "C-461/13", "Weser"), `limit` | Uden argument: mest citerede domme; med: afgørelser der citerer dommen. |

**Praksistolkning (maskinlavet, se PRAKSIS_DESIGN.md)**

| Værktøj | Parametre | Beskrivelse |
|---|---|---|
| `praksislinjer` | `bestemmelse?, emne?, tekst?, styrke?, limit, kun_kontrollerede=false` | Praksislinjer med styrke, aktualitet, ledende afgørelser, overlap/dubletter og `kontrol` (se nedenfor). |
| `hent_praksislinje` | `id, max_udsagn=15` | Én linje med alle retsspørgsmål opdelt i ledende/støttende/afvigende, citater (`citat_verificeret`) og afgørelser; `kontrol` med begrundelse og rettede felter. |
| `soeg_retsspoergsmaal` | `tekst?, bestemmelse?, type?, fra_dato?, til_dato?, udfald?, vaegt?, kun_verificerede=false, limit` | Semantisk + fuldtekst i de enkelte praksisudsagn; hvert resultat viser de praksislinjer, det indgår i. |
| `principielle_afgoerelser` | `lovomraade?, emne?, bestemmelse?, niveau='sandsynlig', fra_dato?, til_dato?, limit, eksterne=false` | Sager, senere afgørelser bygger på (vægtede henvisninger); `eksterne=True`: ofte citerede sager uden for grafen. |
| `om_datagrundlag` | – | Periode og nyeste afgørelse, antal analyser, tekstafsnit, retsspørgsmål, praksislinjer pr. styrke og kontrolstatus, principielle afgørelser, og hvornår praksistolkning og embeddings sidst blev opdateret. |

**Kontrolstatus.** Praksislinjer, der er gennemgået i kvalitetskontrollen (README, "Kvalitetskontrol og rettelser"),
har `p.qa` i grafen. Værktøjerne viser det som `kontrol: {status, vurdering, dato, rettede_felter?, begrundelse?}` med
`status` ∈ {`kontrolleret_korrekt`, `kontrolleret_og_rettet`, `kontrolleret_fejl_ikke_rettet`}. Uden `kontrol` er linjen
ikke kontrolleret.

**Serverens `instructions`** beskriver en arbejdsgang: (1) praksislinjer → hent_praksislinje, (2) nævnets begrundelse
med `hent_afgoerelse(afsnit='naevnets_vurdering')` før konklusioner, (3) bredden med de øvrige værktøjer, (4) svaret
citerer jnr, dato og url, angiver styrke og kontrolstatus og nævner datagrundlagets dato. Ved opstart skrives den
nyeste afgørelses dato ind i instruktionerne (`_saet_nyeste_dato`; står der "i dag", kørte Neo4j ikke ved opstart).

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
- **Model**: `fastembed` lokal ONNX-model (kører på CPU, Windows/Mac/Linux, ingen nøgle). Valgt:
  `paraphrase-multilingual-MiniLM-L12-v2` (384) ud fra en lille dansk retrieval-test og tidsforbrug; de andre
  kandidater var `paraphrase-multilingual-mpnet-base-v2` (768) og `multilingual-e5-large` (1024). Embeddings caches i
  `data/cache/embeddings.sqlite`, så en genopbygning kun beregner nye tekster. Retsspørgsmål og praksislinjer har egne
  vektorindeks (`retsspoergsmaal_embedding`, `praksislinje_embedding`). Model-navn gemmes i grafen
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
| v2 | Praksisværktøjer, principielle afgørelser, kontrolstatus, `om_datagrundlag`, kompakt `hent_afgoerelse` med `fra_tegn`, praksislinjer pr. afgørelse, `ligner_i_indhold`, instruktioner som arbejdsgang | hovedagent |
