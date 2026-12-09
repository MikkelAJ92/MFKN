# Design: Praksistolkning i grafen

Status: v1 · Dato: 2026-12-07 · Bygger på [DESIGN.md](DESIGN.md) og [TOOL_DESIGN.md](TOOL_DESIGN.md)

## 1. Formål

Grafen indeholder i dag *metadata* om afgørelserne (hjemmel, udfald, myndighed, emner) udtrukket
med regex. Den indeholder ikke **hvad nævnet faktisk siger**: hvilke retsspørgsmål der blev afgjort,
hvordan bestemmelserne blev fortolket, og hvilke fakta der var afgørende. Målet er at bygge
**praksistolkning** ind i grafen, så man kan spørge:

- "Hvad er nævnets praksis for, hvornår en nabo er klageberettiget efter mbl § 98?"
- "Hvordan vurderer nævnet kumulation med andre projekter i screeningssager (miljøvurderingsloven § 21)?"
- "Er der sket ændringer i praksis for påbud om støj efter mbl § 42 siden 2015?"
- "Hvilke afgørelser er ledende for spørgsmålet om opsættende virkning?"

… og få svar med **ordrette citater og henvisning til de konkrete afgørelser**.

## 2. Tilgang i to trin

```
Trin 1 (pr. afgørelse)                         Trin 2 (på tværs)
Afgørelse ─LLM─▶ Retsspørgsmål + praksisudsagn ─gruppér─▶ Praksislinje (syntese)
          ▲ metadata + indledning + nævnets vurdering       ▲ pr. bestemmelse/emne, LLM
          └ verifikation: citat skal findes ordret          └ kun id'er fra input accepteres
```

### Trin 1 – Afgørelsesanalyse (én LLM-kørsel pr. afgørelse)

**Input**: metadata fra grafen (titel, dato, jnr, lovområder, hjemmel, udfald, påklaget myndighed,
emner) + indledningen + alle sektioner af typen `naevnets_vurdering` (fra `Tekstafsnit`, i rækkefølge).
Mangler vurderingssektioner (ældre afgørelser), sendes hele teksten. Intet afkortes: den længste
vurdering er ca. 50.000 tokens.

**Output** (struktureret, JSON-skema via structured outputs → Pydantic):

| Felt | Indhold |
|---|---|
| `resume` | 3-5 neutrale sætninger: sagen, spørgsmålet, resultatet |
| `projekttype` | Kort betegnelse, fx "biogasanlæg", "solcellepark", "klapning af havnesediment" |
| `klagertyper` | nabo / forening / virksomhed / ansøger / myndighed / borger / ukendt |
| `retsspoergsmaal[]` | De spørgsmål nævnet tog stilling til (typisk 1-5): |
| · `spoergsmaal` | Formuleret generelt, fx "Er en nabo i 2 km afstand klageberettiget?" |
| · `svar` | Nævnets konklusion i sagen (kort) |
| · `type` | `materiel_fortolkning`, `skoen`, `proces`, `formalitet` (klageret, frist, kompetence), `bevis_oplysning`, `eu_ret` |
| · `bestemmelser[]` | Bestemmelser spørgsmålet angår (fritekst; normaliseres i kode til `Bestemmelse`-noder) |
| · `praksisudsagn` | Den generelle regel/fortolkning nævnet anvender, abstraheret fra sagens fakta (1-3 sætninger) |
| · `afgoerende_fakta[]` | De konkrete forhold der var udslagsgivende |
| · `citat` | Ordret uddrag (≤ 500 tegn) fra afgørelsen, der understøtter praksisudsagnet |
| · `vaegt` | `central` (bærer afgørelsen) / `supplerende` |
| · `henviser_til` | jnr/domme nævnet selv henviser til i forbindelse med spørgsmålet |
| `praksisaendring` | Siger afgørelsen eksplicit, at praksis ændres/fraviges? + begrundelse |

**Verifikation i kode** (ikke i modellen):
- `citat` skal kunne findes ordret i kildeteksten (efter normalisering af mellemrum/bindestreger; ved
  udeladelser `…` i rækkefølge og inden for maks. 2.000 tegns spænd) → `citat_verificeret: true/false`.
  Uverificerede udsagn bevares, men markeres og nedprioriteres.
- `bestemmelser` normaliseres med `extract.laws.normalize_retsakt` → kobles (via `MERGE`) til
  `Bestemmelse`-noder med `metode: "llm/<model>"`; ukendte bevares som tekst.
- Svar der ikke validerer mod skemaet eller ender i `refusal` / `max_tokens` logges og prøves igen.

### Trin 2 – Praksislinjer (syntese på tværs)

1. Gruppér retsspørgsmål efter bestemmelse (for spørgsmål uden bestemmelse: efter emne).
2. Inden for en gruppe: semantisk klyngedeling (embeddings af `spoergsmaal + praksisudsagn`).
   Store grupper (> ~150 udsagn) deles først efter klynge.
3. Én LLM-kørsel pr. klynge med kompakt input (id, sags-jnr, dato, udfald, type, spørgsmål, svar,
   praksisudsagn, afgørende fakta, evt. praksisændring, citat_verificeret) → en eller flere
   **praksislinjer**. `input_hash` beregnes over indholdet (ikke kun id'er), og forældede
   klyngefiler/`Praksislinje`-noder ryddes automatisk ved fuld genindlæsning:

| Felt | Indhold |
|---|---|
| `titel` | fx "Naboers klageberettigelse ved husdyrbrug – afstand og påvirkning" |
| `gaeldende_praksis` | Beskrivelse af praksis med kildehenvisninger `[id]` i teksten |
| `udvikling` | Ændringer over tid (med årstal og afgørelser) |
| `styrke` | `fast_praksis` (≥ 5 konsistente), `begyndende`, `enkeltstaaende`, `uklar_modstridende` |
| `ledende[]`, `stoettende[]`, `afvigende[]` | Id'er på retsspørgsmål i input |

Id'er der ikke findes i input afvises i kode. Praksislinjer er **synteser** og markeres sådan i
værktøjerne: man skal altid kunne gå fra linje → retsspørgsmål → citat → afgørelse.

### 2a. Tid og lovskift (trin 2, `praksislinjer-v2`)

Korpusset spænder fra 1994 til i dag, og flere love er afløst undervejs. Derfor
([`praksis/lovhistorik.py`](../src/mfkn_graph/praksis/lovhistorik.py)):

- **Dagældende lov.** En bestemmelse normaliseret til en nuværende lov, men brugt i en afgørelse fra før lovens
  ikrafttræden, får en key for den dagældende lov. Eksempel: "miljøvurderingsloven § 3" i 2014 er lov om
  miljøvurdering af planer og programmer (2004), ikke § 3 i loven fra 2016. Den nye key kobles ikke forkert i grafen.
- **Lovfamilier.** Bestemmelser, der regulerer det samme på tværs af reformer (VVM-bekendtgørelsen, planlovens
  § 11 g, miljøvurderingsloven, VVM/SMV-direktivet; NMKN-/MFKN-loven; husdyrbrugloven), grupperes efter familie og
  klyngedeles semantisk i stedet for efter paragrafnummer. Så kan én praksislinje følge et retsspørgsmål over 30 år.
- **Kronologi og lovskift i input.** Udsagnene sendes kronologisk med de anvendte bestemmelser, og familiens lovskift
  sendes med. Modellen skal skelne mellem ændringer, der skyldes lovskift, og egentlige praksisændringer.
- **Aktualitet.** Modellen sætter `aktualitet` (`gaeldende`/`usikker`/`forladt`) med begrundelse. Koden beregner
  `senest_bekraeftet` (nyeste ledende/støttende udsagn) og `lovskift_efter` (familiens lovskift efter den dato).
  MCP-værktøjerne viser felterne og advarer om praksis, der kun er bekræftet før et lovskift.

Tabellen over familier og lovskift er et **udkast** (`verificeret: False`) og skal gennemgås af en fagperson. Ændringer
i tabellen ændrer gruppernes input-hash, så de berørte grupper køres igen ved næste `mfkn-graph praksislinjer`.
Trin 2 har sin egen promptversion, så ændringer her ikke gør de betalte trin 1-analyser forældede.

## 3. Grafmodel (tilføjelser)

```
(:Retsspoergsmaal {id, spoergsmaal, svar, type, praksisudsagn, afgoerende_fakta[], citat,
                   citat_verificeret, vaegt, model, prompt_version, embedding})
   -[:I_AFGOERELSE]->(:Afgoerelse)
   -[:DOKUMENTERET_I]->(:Tekstafsnit)            (når verificeret citat genfindes i et afsnit)
   -[:VEDROERER {metode}]->(:Bestemmelse)
   -[:CITERER_AFGOERELSE {metode}]->(:Afgoerelse | :ReferenceAfgoerelse)
   -[:CITERER_DOM {metode}]->(:Dom)

(:Afgoerelse) + properties: analyse_resume, projekttype, klagertyper[], praksisaendring,
                            praksisaendring_begrundelse, analyse_model, analyse_version
   -[:KLAGET_AF {metode}]->(:KlagerType {navn})

(:Praksislinje {id, titel, gaeldende_praksis, udvikling, styrke, aktualitet, aktualitet_begrundelse,
                senest_bekraeftet, lovskift_efter[], lovfamilie, antal_afgoerelser, periode_fra, periode_til,
                qa (JSON fra kvalitetskontrollen), kontrol_status, kontrol_dato, kontrol_kilde, kontrol_begrundelse,
                input_hash, model, opdateret, embedding})
   -[:BASERET_PAA {rolle: 'ledende'|'stoettende'|'afvigende'}]->(:Retsspoergsmaal)
   -[:VEDROERER]->(:Bestemmelse | :Emne)
```

Vektorindeks på `Retsspoergsmaal.embedding` og `Praksislinje.embedding` (samme lokale model som
`Tekstafsnit`), fuldtekstindeks på spørgsmål/praksisudsagn.

## 4. Kørsel, økonomi og sporbarhed

- **Claude API, Message Batches** (50 % rabat, asynkront, typisk < 1 time). `custom_id` = afgørelses-id.
- **Model**: `claude-opus-5-5` som standard (bedst til juridisk læsning på dansk); kan vælges med
  `--model`. Effort `medium` til trin 1, `high` til trin 2.
- **Rå svar gemmes** i `data/llm/analyse/{id}.json` og `data/llm/praksislinjer/*.json` (git-ignoreret)
  med model, prompt-version og token-forbrug, så grafen kan genopbygges uden nye API-kald.
- **Inkrementelt**: kun afgørelser uden analyse eller med ældre `prompt_version`.
- **Omkostningsestimat før kørsel**: `count_tokens` på et udsnit → estimat; kørsel kræver `--yes`.
  Overslag for hele korpus (3.762 afgørelser, ca. 9 mio. input-tokens) med batch-rabat:
  Opus 5.5 ≈ 100-130 USD for trin 1 + 20-40 USD for trin 2; Sonnet 5.5 ≈ halvdelen.
- **API-adgang**: `anthropic.Anthropic()` med nøgle fra `ANTHROPIC_API_KEY` eller `ant auth login`.
  `base_url` sættes eksplicit til `https://api.anthropic.com` (kan overstyres med
  `MFKN_ANTHROPIC_BASE_URL`), så et fremmed `ANTHROPIC_BASE_URL` i miljøet ikke bruges.

## 5. Kvalitet

- **Pilot** (40 afgørelser, stratificeret på lovområde, årti og udfald) før fuld kørsel.
- **Gennemgangsark** (HTML) til fagperson: hver afgørelse med link, udtrukne retsspørgsmål, citater
  og felter til vurdering (korrekt / delvist / forkert + kommentar). Bruges til at justere prompten.
- **Automatiske tjek**: andel verificerede citater (mål > 95 %), andel med ≥ 1 central
  retsspørgsmål, andel koblet til `Bestemmelse`, skema-fejl.

## 6. Værktøjer (MCP, tilføjelser)

| Værktøj | Beskrivelse |
|---|---|
| `praksislinjer` | `bestemmelse? \| emne? \| tekst?` → praksislinjer med styrke, ledende afgørelser og kildehenvisninger |
| `hent_praksislinje` | Én linje fuldt ud med alle retsspørgsmål, citater og afgørelser |
| `soeg_retsspoergsmaal` | Semantisk + fuldtekst over spørgsmål/praksisudsagn med filtre (bestemmelse, type, periode, udfald) |
| `hent_afgoerelse` (udvidet) | Inkluderer analysen (resumé, retsspørgsmål, citater) |

Serverens instruktioner: praksislinjer og praksisudsagn er maskinlavede synteser; citér altid de
underliggende afgørelser og citater, og læs afgørelsen ved juridisk brug.

## 7. Byggeplan

| Fase | Opgave | Ejer |
|---|---|---|
| A | `praksis/` (prompt, skema, input-bygning, batch-kørsel, verifikation, loader, CLI), tests med mock-svar | Sonnet-agent |
| B | Pilot på 40 afgørelser (kræver API-nøgle) + gennemgangsark | hovedagent |
| C | Fuld kørsel trin 1 → trin 2 → load → MCP-værktøjer | Sonnet-agent(er) |
