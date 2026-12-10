# MFKN-graf

Grafdatabase (Neo4j) over Miljø- og Fødevareklagenævnets afgørelser fra
<https://mfkn.naevneneshus.dk> inden for **Havmiljøloven**, **Miljøbeskyttelsesloven**,
**Miljøvurdering af konkrete projekter** og **Miljøvurdering af planer og programmer**
(ca. 3.800 afgørelser, 1994 → i dag).

Design og datamodel: [docs/DESIGN.md](docs/DESIGN.md).

**Brug grafen fra Claude:** se [docs/MCP_SETUP.md](docs/MCP_SETUP.md) – opsætning af MCP-værktøjet
`mfkn-praksis` i Claude Desktop / Claude Code (design: [docs/TOOL_DESIGN.md](docs/TOOL_DESIGN.md)).
14 værktøjer: søgning, afgørelser afsnit for afsnit, praksislinjer med kontrolstatus, principielle afgørelser og
`om_datagrundlag`. Den færdige database (med praksistolkning og embeddings) hentes med `python scripts/hent_dump.py`
fra branchen `data-dump` og importeres i Neo4j Desktop.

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
| `mfkn-graph export-csv` | CSV-filer til `neo4j-admin database import` |
| `mfkn-graph all [--full]` | scrape + extract + load + embed |
| `mfkn-graph viewer [--zip]` | Eksporterer grafen til en statisk viewer (`data/viewer/`) og åbner den i browseren; se nedenfor |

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
mfkn-graph gennemgang                      # HTML-ark til fagperson: data/llm/gennemgang.html
mfkn-graph analyse --alle --yes            # fuld kørsel
mfkn-graph praksislinjer --yes             # trin 2
mfkn-graph load-praksis                    # → Neo4j (ingen API-kald); nye MCP-værktøjer: praksislinjer, hent_praksislinje, soeg_retsspoergsmaal
```

Detaljer, omkostninger og gennemgangsprocessen: [docs/PRAKSIS_KOERSEL.md](docs/PRAKSIS_KOERSEL.md).

**Datagrundlaget (december 2026).**

| | |
|---|---|
| Afgørelser | 3.813, fra 11.4.1994 til 1.12.2026, alle analyseret |
| Retsspørgsmål | 12.458 |
| Praksislinjer | 4.302 i 741 grupper: 1.559 fast praksis, 2.041 begyndende, 693 enkeltstående og 9 uklare/modstridende |
| Kontrollerede praksislinjer | 80 (29 korrekte, 51 rettet), se *Kvalitetskontrol og rettelser* |
| Dubletter | 796 linjer er dubletter af 569 hovedlinjer; 1.904 par overlapper (se *Overlap og dubletter*) |
| Principielle afgørelser | 74 principielle, 93 sandsynlige og 266 mulige |
| Klagertype | ukendt for 63 afgørelser (1,7 %) |

Tallene kan tjekkes med MCP-værktøjet `om_datagrundlag` eller med Cypher i Neo4j Browser.

**Overlap og dubletter.** Trin 2 kører gruppe for gruppe (pr. bestemmelse eller emne), så den samme regel kan blive
skrevet flere gange: fx kumulation under vvm-bekendtgørelsens § 3, bilag 2 og bilag 3, eller "Genoptagelse af
afsluttede klagesager" under mange bestemmelser. Efterbehandlingen (`praksis/efterbehandling.py`, ingen API-kald)
sammenligner linjernes embeddings (cosinus) og deres afgørelser:

- **Overlap** (`OVERLAPPER_MED`): cosinus ≥ 0,93, eller ≥ 0,90 med fælles retsspørgsmål eller mindst halvdelen af den
  mindste linjes afgørelser til fælles.
- **Dublet** (`dublet_af`) – samme regel, når en af disse gælder:
  - cosinus ≥ 0,95, eller ≥ 0,94 med fælles grundlag som ovenfor;
  - cosinus ≥ 0,88, mindst 2 fælles afgørelser og mindst 80 % af den mindste linjes afgørelser til fælles;
  - samme titel (uden hensyn til store/små bogstaver og tegnsætning) og cosinus ≥ 0,85.
- Dubletterne samles om den stærkeste linje (styrke, så antal afgørelser) som en stjerne uden kædning, så to
  forskellige regler ikke smelter sammen via en tredje. Dubletter slettes ikke: `praksislinjer` folder dem ind under
  hovedlinjen ("overlappende" med `dublet: true`), og vieweren mærker dem "Dublet" og kan skjule dem.

**Nye afgørelser og stabile grupper.** Når trin 2 køres igen (uden `--force`), beholder retsspørgsmålene deres
klynge fra sidste kørsel, og nye retsspørgsmål lægges i den nærmeste klynge (`praksis/run.py`, `TOLERANCE`). Kun
grupper, hvis input har ændret sig (ny `input_hash`), sendes til Claude igen; resten genbruges uændret.

**Kvalitetskontrol og rettelser.** Praksislinjerne i `data/llm/praksislinjer/` er rå modeloutput og overskrives, når
trin 2 køres igen. Kontrollerede linjer og manuelle rettelser ligger derfor for sig i `data/llm/qa/rettelser.json`
og lægges oven på ved hver `load-praksis` (`praksis/rettelser.py`):

```json
{"rettelser": [{"id": "pl-…", "input_hash": "…", "vurdering": "korrekt|delvist|forkert", "dato": "2026-12-08",
                "kilde": "praksislinjer_faste_claude_qa.json", "begrundelse": "…",
                "felter": {"styrke": "begyndende", "gaeldende_praksis": "… [uuid#rs1] …"}}]}
```

- `felter` må kun rette `titel`, `gaeldende_praksis`, `udvikling`, `aktualitet_begrundelse`, `styrke` og
  `aktualitet`, og henvisninger (`uuid#rsN`) skal være blandt linjens egne kilder; ellers afvises rettelsen med en
  advarsel. Tom `felter` betyder, at linjen er kontrolleret og fundet korrekt.
- `input_hash` er gruppens fingeraftryk, da linjen blev kontrolleret. Er gruppen syntetiseret igen siden, kan linjerne
  være omnummereret, så rettelsen springes over og tælles som `foraeldet`: linjen skal kontrolleres igen (en ny
  rettelse kan pege på den gamle med `afloeser`). `load-praksis` logger fx
  `rettelser: {'kontrolleret': 80, 'rettet': 51, 'afvist': 0, 'ukendt_linje': 0, 'foraeldet': 0}`.
- Resultatet gemmes som `p.qa` på praksislinjen i Neo4j og vises i vieweren som "Kontrolleret",
  "Kontrolleret og rettet" eller "Kontrolleret: fejl fundet", med de rettede felter og kontrollens begrundelse.
- Er trin 2 kørt igen, findes de nye efterfølgere af de kontrollerede linjer via fælles kilder og titel, og
  `scripts/qa_pakker.py` bygger kontrolpakker (linjen, den tidligere kontrol og alle kilder);
  `scripts/qa_fuldtekst.py` søger i afgørelsernes fulde tekst. De gamle rettelser flyttes til `data/llm/qa/arkiv/`.
- `rettelser.anvend_i_graf()` lægger rettelserne direkte i en eksisterende graf (og embedder rettede linjer igen)
  uden at køre hele `load-praksis`.

**Embeddings-cache.** `data/cache/embeddings.sqlite` gemmer alle beregnede embeddings (nøgle: model + tekst), så
`load-praksis` og `embed` kun beregner nye eller ændrede tekster. Bemærk, at `mfkn-graph load` som standard nulstiller
hele grafen; kør derefter `load-praksis`, `principielle` og `embed` igen.

## Viewer (uden Neo4j)

`mfkn-graph viewer` eksporterer grafen til en statisk side i `data/viewer/` (ca. 62 MB) og åbner den på
http://127.0.0.1:8765/. Siden kræver hverken Neo4j, Python eller internet: den kan også åbnes direkte ved at
dobbeltklikke på `index.html`, så kolleger kan få en zip (`mfkn-graph viewer --zip`) eller et delt link.

- **Afgørelse:** henvisninger som tidslinje (tidligere sager, den henviser til, og senere sager, der henviser til den,
  farvet efter sammenhæng), principiel-markering, resumé, retsspørgsmål med citater, praksislinjer og bestemmelser.
- **Praksislinje:** gældende praksis med henvisninger til afgørelserne, tidslinje over ledende/støttende/afvigende
  afgørelser med lovskift, aktualitet og advarsler, overlappende linjer.
- **Bestemmelse:** afgørelser pr. år med lovskift, praksislinjer og afgørelser. En afgørelse tæller med, hvis den har
  bestemmelsen som hjemmel, henviser til den, eller har et retsspørgsmål, der angår den. Det sidste er nødvendigt
  for bilag og kapitler (fx miljøvurderingsloven bilag 6: 202 afgørelser), som afgørelsernes egne henvisninger ikke
  peger på. Vieweren har 1.262 bestemmelser (mindst to afgørelser eller én praksislinje).
- Søgning på journalnummer, titel, praksislinje og bestemmelse (forkortelser som `mbl § 42` virker). Skriver man et
  helt spørgsmål, eller giver de præcise ord få træf, viser søgningen også de bedste match fra fuldtekstindekset
  (BM25) og en knap, der sender spørgsmålet videre til Spørg-siden.
- **Nævnets begrundelse i fuld tekst:** afgørelsessiden kan folde nævnets vurdering og afgørelse ud (afsnittene
  "Nævnets vurdering"/"Afgørelse", ellers hele teksten, højst 60.000 tegn). Teksten bygges ved eksport fra `data/raw`
  (`viewer/begrundelse.py`, uafhængigt af Neo4j og embeddings), pakkes som gzip+base64 i `data/t/NN.js` og hentes
  først, når den foldes ud. Resten af afgørelsen linkes til mfkn.naevneneshus.dk.
- **Lignende afgørelser og praksislinjer** (`data/naboer.js`) beregnes ved eksport ud fra embeddings af
  afgørelsesteksten (tekstafsnit) og retsspørgsmålene; mangler tekstafsnittene, bruges kun retsspørgsmålene.
- **Spørg med dokument** (kun når siden er publiceret som Claude-artifact): upload en rapport (PDF, Word eller tekst,
  eller indsæt teksten) og spørg Claude. Claude udtrækker bestemmelser og søgeord, siden søger lokalt i
  `data/fuldtekst.js` (BM25), og Claude kan slå praksislinjer, afgørelser, bestemmelser og dokumentet op med
  værktøjer, herunder nævnets begrundelse i fuld tekst (`hent_begrundelse`, i dele á 18.000 tegn, så Claude kan
  citere ordret). Henvisninger vises som links og kontrolleres mod datasættet. Hvert svar dateres ("Besvaret …") med
  datagrundlagets dato, og Claude får besked om, at nyere afgørelser ikke indgår. Dokumentet læses i browseren
  (`dokumentlaeser.js`, ingen eksterne biblioteker) og sendes kun til Claude på brugerens egen konto.
- **Historik pr. bruger** (`historik.js`, capabilities `db` + `user`): hver samtale gemmes automatisk efter hvert svar
  som ét dokument i brugerens private område i artifactets database (`data/users/<id>/<samtale-id>`). Kun brugeren
  selv kan læse det, heller ikke sidens ejer. Det uploadede dokument gemmes aldrig, kun dets navn. "Dine tidligere
  samtaler" viser de nyeste 100; en samtale kan genåbnes og fortsættes (uden dokumentet) eller slettes, og brugeren kan
  slå automatisk gemning fra. Det kræver adgang som bidragyder eller højere; med læseadgang vises historikken ikke som
  gemmende. Lokalt (zip/server) er historikken slået fra.
- **Eksport af samtalen:** knapperne "Word", "Markdown" og "Kopiér" gemmer hele samtalen (spørgsmål, svar, tidspunkter, datagrundlag og kildeliste med
  journalnumre, datoer og links til mfkn.naevneneshus.dk). Selve dokumentet kommer ikke med, kun dets navn. Word-filen
  bygges i browseren uden eksterne biblioteker (`eksport.js`). Som artifact kræver filgemning `downloads`-kapabiliteten.

`--ingen-eksport` viser en eksisterende eksport uden Neo4j; `--kun-eksport --ud MAPPE` skriver siden uden at starte serveren.

## Udvikling

```bash
pip install -e '.[dev]'
pytest                                   # enhedstests (ingen netværk/Neo4j)
MFKN_TEST_NEO4J=1 pytest -m neo4j        # integrationstests – SLETTER databasen, brug en test-instans
```
