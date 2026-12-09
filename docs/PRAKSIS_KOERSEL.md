# Kørsel af praksistolkning

Design: [PRAKSIS_DESIGN.md](PRAKSIS_DESIGN.md). Koden ligger i `src/mfkn_graph/praksis/`. Alt der kalder Claude API'et
kræver `--yes`; uden `--yes` udskrives kun et omkostningsestimat.

## 1. API-adgang

Kun trin 1 og 2 bruger API'et. Opbygning af grafen, `load-praksis`, `gennemgang` og MCP-værktøjerne gør ikke.

1. **Anbefalet, på din egen maskine:** `ant auth login` (åbner browseren). SDK'en finder selv profilen.
2. **Alternativt** en API-nøgle i `ANTHROPIC_API_KEY`.
3. **`MFKN_ANTHROPIC_API_KEY`** har forrang, hvis den er sat. Brug den i cloud-sessioner (fx Claude Code on the web), hvor
   `ANTHROPIC_API_KEY` ikke må sættes, fordi den ville påvirke Claude Code selv.

`base_url` sættes altid eksplicit til `https://api.anthropic.com` (kan overstyres med `MFKN_ANTHROPIC_BASE_URL`), så et
fremmed `ANTHROPIC_BASE_URL` i miljøet aldrig bruges. Andre indstillinger: `MFKN_PRAKSIS_MODEL` (default
`claude-opus-5-5`), `MFKN_OUTPUT_TOKENS_PR_AFGOERELSE` (estimat, default 2500), `MFKN_ANALYSE_MAX_TOKENS` (16000).

## 2. Omkostningsestimat (gratis)

```
mfkn-graph analyse --pilot 40          # estimat for 40 afgørelser, intet kørt
mfkn-graph analyse --alle              # estimat for hele korpus (springer gyldige analyser over)
mfkn-graph analyse --alle --model claude-sonnet-5-5
mfkn-graph analyse --pilot 40 --lokalt-estimat   # uden API-kald overhovedet (tegn/3,3)
```

Med API-adgang bruges `count_tokens` på 8 afgørelser, skaleret op efter tegn; uden adgang (eller hvis kaldet fejler)
falder estimatet tilbage til et lokalt skøn. Outputtet antages at være ca. 2.500 tokens pr. afgørelse inkl. thinking.
Priser (pr. mio. tokens, batch = 50 %): Opus 5.5 $4/$20, Sonnet 5.5 $2/$10, Haiku 5.5 $0,10/$0,50 (`config.LLM_PRISER`).

Lokalt skøn (batch), med nuværende graf:

| | Trin 1, pilot 40 | Trin 1, alle 3.809 | Trin 2 (grov) |
|---|---|---|---|
| Opus 5.5 | ca. $1,4 | ca. $127 | ca. $10-30 |
| Sonnet 5.5 | ca. $0,7 | ca. $63 | ca. $5-15 |
| Haiku 5.5 | ca. $0,04 | ca. $3 | ca. $0,3-1 |

Trin 2-tallet afhænger af, hvor mange retsspørgsmål der peger på samme bestemmelse; kør `mfkn-graph praksislinjer` (uden
`--yes`) efter trin 1 for et skøn på de faktiske grupper.

## 3. Pilot

```
mfkn-graph analyse --pilot 40 --yes        # Message Batches (typisk < 1 time); poller med backoff
mfkn-graph gennemgang                      # skriver data/llm/gennemgang.html
```

Pilotudtrækket er stratificeret på lovområde × årti × udfald og deterministisk. Små kørsler kan tages direkte:
`--direkte` (ét kald ad gangen, ingen rabat). Afbrydes kørslen, står batch-id'et i `data/llm/batches.json` og i
outputtet: `mfkn-graph analyse --resume <batch-id>`.

Rå svar gemmes pr. afgørelse i `data/llm/analyse/<id>.json` (model, prompt-version, token-forbrug, stop_reason, batch-id,
validerede data og verifikation). Fejl (skema, refusal, max_tokens, API-fejl) står i `data/llm/fejl_analyse.json`; de
genkøres automatisk, når du kører samme kommando igen. Kørslen skriver til sidst nøgletal: andel verificerede citater
(mål > 95 %), andel afgørelser med mindst ét centralt retsspørgsmål, andel bestemmelser koblet til grafen.

## 4. Gennemgang

Åbn `data/llm/gennemgang.html` i en browser. For hvert retsspørgsmål: kontrollér spørgsmål, praksisudsagn, vægt og
bestemmelser mod afgørelsen (link i titlen); citatet er grønt, hvis det findes ordret i teksten, ellers rødt. Vælg
korrekt/delvist/forkert, skriv evt. en kommentar, og tryk "Eksportér vurderinger" (downloader `vurderinger.json`).
Justér derefter `prompts.py` (bump `PROMPT_VERSION`) og kør pilotens afgørelser igen med `--ids … --force`.

## 5. Fuld kørsel

```
mfkn-graph analyse --alle                  # estimat
mfkn-graph analyse --alle --yes            # trin 1 (springer afgørelser med gyldig analyse over)
mfkn-graph praksislinjer                   # estimat for trin 2
mfkn-graph praksislinjer --yes             # trin 2: grupperer, klyngedeler store grupper med embeddings, syntetiserer
mfkn-graph load-praksis                    # data/llm → Neo4j, ingen API-kald
```

Trin 1 er inkrementelt (kun afgørelser uden analyse med samme prompt-version og model) og medsender nu et afkortet
`<klagen>`-uddrag (maks. 2.500 tegn, udeladt fra citat-verifikation) så `klagertyper` kan identificeres direkte. Trin 2
genkører kun grupper, hvis inputtet (id'er eller indhold) er ændret.

`load-praksis` er idempotent; det erstatter en afgørelses gamle retsspørgsmål og en gruppes gamle praksislinjer, rydder
forældede praksislinjer, gen-normaliserer `bilag`/`kap.`-bestemmelser og `UFR:`-domshenvisninger, og lægger manuelle
QA-rettelser fra `data/llm/qa/rettelser.json` på (kun når `input_hash` matcher; ellers markeres linjen som
`foraeldet_kontrol`). Det tilføjer noderne `Retsspoergsmaal` og `Praksislinje`, vektorindeksene
`retsspoergsmaal_embedding` og `praksislinje_embedding`, fuldtekstindeksene `retsspoergsmaal_tekst` og
`praksislinje_tekst`, samt range-indeks på `aktualitet` og `kontrol_status`, og sætter `analyse_*`-properties på
`Afgoerelse`. Eksisterende data slettes aldrig.

### Efterudfyldning af `klagertyper` på ældre analyser

Har eksisterende analyser i `data/llm/analyse/` mange `klagertyper: ["ukendt"]`, kan de efterudfyldes målrettet uden
at genkøre trin 1:

```
mfkn-graph klagertyper                     # pas A (gratis regex på klagen-sektionen; løser ~74 % af ukendt)
mfkn-graph klagertyper --med-llm           # pas A + estimat for pas B (Haiku på resterende tvetydige sager)
mfkn-graph klagertyper --med-llm --yes     # pas A + pas B (Haiku batch)
mfkn-graph load-praksis                    # indlæs de opdaterede klagertyper i Neo4j
```

## 6. MCP

Efter indlæsning svarer `praksislinjer` (inkl. `aktualitet`-filter og `kontrol_status`), `hent_praksislinje` og
`soeg_retsspoergsmaal` (og `hent_afgoerelse` med en `analyse`-nøgle). Før indlæsning svarer de med en forklarende
bemærkning. Genstart MCP-serveren efter indlæsning.

## Kendte begrænsninger

- Trin 2 læser analyserne fra `data/llm/analyse` (ikke fra grafen); kør derfor kommandoerne på samme maskine/data-mappe.
- Citat-verifikation viser, at citatet findes i den tekst modellen fik, ikke at udsagnet er rigtigt tolket.
- Bestemmelser normaliseres med samme regler som MCP-værktøjerne; ukendte love/paragraffer bevares kun som tekst
  (`bestemmelser_tekst`) og kobles ikke.
- `gennemgang` viser alle gyldige analyser i `data/llm/analyse`; brug `--ids` for at afgrænse til pilotsættet.
