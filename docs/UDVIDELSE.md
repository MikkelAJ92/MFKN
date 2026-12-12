# Udvidelse: hvilke lovområder skal ind næste gang?

Status: bølge 1 implementeret i koden, afventer kørsel · Dato: 2026-12-12 · Bygger på [DESIGN.md](DESIGN.md), [PRAKSIS_DESIGN.md](PRAKSIS_DESIGN.md)

## 1. Konklusion

Tag næste gang **fire lovområder** ind: **Jordforureningsloven**, **Vandforsyningsloven**,
**NBL – beskyttede naturtyper (§ 3)** og **Miljømålsloven og vandplanlægningsloven**.

De fire dækker de sagstyper, vi oftest rådgiver om ved siden af miljøvurdering og
miljøbeskyttelse: § 8-tilladelser og kortlægning (EDD), vandindvindingstilladelser med
påvirkning af § 3-natur og Natura 2000, og udledninger målt mod miljømål. Nævnet bruger
dem allerede i de afgørelser, vi har: retsakterne er kendt i `law_vocab.py`, og
`LOVOMRAADE_HOVEDRETSAKT` har dem på plads. Vi får altså de afgørelser, som den
nuværende graf henviser til, men ikke indeholder.

Derefter, i bølge 2: **Husdyrbrugloven** (stor, men tæt koblet til habitatvurdering),
**Råstofloven**, **Vandløbsloven** og **Kystbeskyttelsesloven**. Fødevare-, landbrugsstøtte-
og veterinærområderne holdes ude.

> **Antal er ikke verificeret.** Portalen afviser forbindelser fra cloud-sessionen, så
> antallet af afgørelser pr. lovområde er ikke målt. Kør `mfkn-graph lovomraader` lokalt (§ 5)
> og justér rækkefølgen i bølge 1-2, hvis tallene overrasker. Især overlappet med de fire
> nuværende områder er det bedste mål for, hvor meget et område beriger grafen.

## 2. Kriterier

| Kriterium | Hvorfor |
|---|---|
| **Faglig relevans** | Bruges området i vores leverancer (MKV, EDD, § 3-/habitatvurderinger, § 8, vandindvinding, udledning)? |
| **Kobling til grafen** | Overlap med nuværende lovområder og krydshenvisninger (fx MV-sager der vurderer § 3 eller habitat). Høj kobling gør praksislinjer og citationsnetværk bedre. |
| **Udtræksindsats** | Hvor godt passer den regex-baserede udtrækning (hjemmel, udfald, myndighed, emner)? Nye emner kræver nye mønstre i `vocab.py`. |
| **Volumen og pris** | Flere afgørelser giver mere scrape-tid, flere embeddings og flere LLM-kald. Trin 1 koster ca. $0,033 pr. afgørelse med Opus 5.5 i batch (≈ $127 for 3.809), ca. det halve med Sonnet 5.5. |

## 3. Vurdering af alle 31 lovområder på portalen

Lovområderne er hentet fra `GET /api/sitesettings` den 12.12.2026.

### I scope i dag

Havmiljøloven · Miljøbeskyttelsesloven · Miljøvurdering af konkrete projekter ·
Miljøvurdering af planer og programmer.

### Bølge 1: tag ind nu

| Lovområde | Begrundelse | Særlige behov ved udtræk |
|---|---|---|
| **Jordforureningsloven** | § 8-tilladelser, kortlægning V1/V2, påbud efter §§ 40-41, områdeklassificering og jordflytning. Det er direkte input til EDD og § 8-ansøgninger, og der er tæt kobling til mbl (påbud og ansvar). | Emner: "§ 8-tilladelse", "kortlægning V1/V2", "jordflytning/anmeldelse", "områdeklassificering". Region som påklaget myndighed (findes i `vocab.py`). |
| **Vandforsyningsloven** | Vandindvindingstilladelser (§§ 20, 26), BNBO, sløjfning og påbud. Sagerne vurderer ofte påvirkning af § 3-natur, vandløb og Natura 2000 (habitatbekendtgørelsen § 7), så de passer til naturvurderinger ved vandindvinding. | Emner: "vandindvindingstilladelse", "BNBO/indsatsplan". "grundvand/BNBO/pesticider" og "boring/brønd" findes allerede. |
| **NBL – beskyttede naturtyper** | § 3-dispensationer og -registreringer, fx "er arealet § 3-natur?". Det er centralt for § 3-naturanalyser og for MKV-afsnit om natur, og mange MV-afgørelser vurderer § 3 som en del af screeningen. | Emner: "§ 3-registrering/tilstandsændring", "§ 3-dispensation". Fredningsnævn og kommune som myndighed. Ældre NKN-resuméer giver lavere dækning. |
| **Miljømålsloven og vandplanlægningsloven** | Vandområdeplaner, indsatsprogrammer og forringelsesforbuddet (Weser-dommen C-461/13). Det hænger direkte sammen med mbl § 28-udledninger og MFS-vurderinger. Formentlig lille, så prisen er lav. | Emner: "vandområdeplan/indsatsprogram", "forringelse af tilstand". Gode retsaktsalias findes allerede (vandrammedirektivet, miljømålsbekendtgørelsen). |

### Bølge 2: når bølge 1 er valideret

| Lovområde | Begrundelse | Forbehold |
|---|---|---|
| **Husdyrbrugloven** | Det største sammenhængende korpus om habitatvurdering (ammoniak, Natura 2000, bilag IV) og om lugt og naboforhold. Praksis kan overføres til MKV-habitatafsnit. | Formentlig et af de største områder, så scrape, embeddings og LLM koster mest her. Mange sager er rutineprægede. Ryk den til bølge 1, hvis vi rådgiver om husdyr og biogas. |
| **Råstofloven** | Råstoftilladelser og -planer er ofte sammen med miljøvurdering (VVM-pligt for grusgrave). Der er kobling til jordforurening og grundvand. | Regionen er myndighed. Emnet "råstofindvinding" findes allerede. |
| **Vandløbsloven** | Regulativer, restaurering og vandløbsprojekter, ofte med habitat- og vandplanspørgsmål. Supplerer bølge 1's vandområde. | Kommunen er myndighed. Emnet "vandløb/søer" findes. |
| **Kystbeskyttelsesloven** | Kystbeskyttelsesanlæg. Der er kobling til havmiljø (klapning), miljøvurdering og klimatilpasning. | Formentlig lille. Emnet "havn/kyst" findes. |

### Bølge 3: efter behov

| Lovområde | Vurdering |
|---|---|
| NBL – beskyttelseslinier | Mange dispensationssager for strand-, sø-, å- og skovbyggelinjer, ofte for enkelthuse. Relevant for energianlæg (sol, vind) i det åbne land, men har lav værdi pr. afgørelse. |
| NBL – øvrige | Blandet indhold (bl.a. adgangsregler og artsbeskyttelse). Undersøg indholdet før beslutning. |
| NBL – fredningsområdet / Fredning mv. | Fredningssager og dispensationer fra fredninger. Har nicheværdi ved projekter i fredede områder. |
| Skovloven | Fredskov og skovrejsning. Nicheværdi. |
| Museumsloven | Fortidsminder og diger (§ 29). Kan være relevant for anlægsprojekter, men er perifer. |
| Aktindsigt | Procesret (miljøoplysningsloven). Lille, men nyttig for formalitetsspørgsmål på tværs. |
| Øvrige lovområder | Ukendt indhold. Se volumen og eksempler før beslutning. |

### Holdes ude

Arealstøtte · Dyresundhed og -velfærd · Dyrlægelov · Fiskeri · Foder · Fødevarer ·
Krydsoverensstemmelse og konditionalitet · Landbrugsloven · Planter · Projektstøtte · Økologi.

De er fødevare-, støtte- og veterinærret med andre myndigheder (Landbrugsstyrelsen,
Fødevarestyrelsen), andre afgørelsestyper og næsten ingen kobling til miljøretten i grafen.
De ville udvande søgning og praksislinjer.

### Uden for MFKN: planloven

Planlovssager (lokalplaner, landzone) afgøres af **Planklagenævnet**, ikke MFKN, og ligger
derfor ikke på denne portal. Det er højt relevant for MKV-arbejde. Undersøg, om Planklagenævnets
portal hos Nævnenes Hus har samme API. Hvis den har, kræver det kun en ekstra `BASE_URL`.

## 4. Hvad kræver det i koden?

Scraperen er allerede bygget til flere lovområder (dedup på id, `_lovomraade_ids`), og
`LOVOMRAADE_HOVEDRETSAKT` kender bølge 1-3. Pr. bølge skal vi:

1. Tilføje id'erne til `config.LOVOMRAADER` (id'er i tabellen nedenfor).
2. Udvide emnetaksonomien i `extract/vocab.py` med de nævnte emner og tilføje fixtures i
   `tests/fixtures/` med 2-3 afgørelser pr. nyt område og håndannoterede forventninger.
3. Køre `mfkn-graph scrape && extract && stats` og tjekke dækningen pr. lovområde,
   inden vi loader.
4. Køre `load` og `embed` (inkrementelt: kun nye afgørelser får `Tekstafsnit`).
5. Køre praksistolkningen: først `analyse --pilot` stratificeret på de nye områder,
   gennemgangsark til fagperson, derefter `--alle`. Kør `praksislinjer` igen, så linjer
   på tværs (fx habitat og § 3) får de nye afgørelser med.
6. Hæve tærsklen i `scripts/cloud_setup.sh` (`n < 3000`), så en delvist loadet graf
   opdages.

| Lovområde | Portal-id |
|---|---|
| Jordforureningsloven | `15439758-bad4-442a-8b00-dfc9a94f62e3` |
| Vandforsyningsloven | `5082bcee-b3ce-4a75-b615-0b76c7dc4bed` |
| NBL – beskyttede naturtyper | `65a6d80e-f89c-4575-9147-4aa8f50344be` |
| Miljømålsloven og vandplanlægningsloven | `462d19b0-c662-44ab-ae52-5826e3cc7b7b` |
| Husdyrbrugloven | `15fb3eac-8420-4c96-8005-168c54234680` |
| Råstofloven | `29e672b5-9460-48cd-b352-00df5c7e8a1c` |
| Vandløbsloven | `6fc0d44d-2f3f-4e14-bf25-94059f349509` |
| Kystbeskyttelsesloven | `42f6c073-58ef-44c7-8c1d-3654e7acac3e` |

## 5. Mål volumen og overlap før beslutning

```
mfkn-graph lovomraader             # ca. 140 kald (≥ 1 s mellemrum) → tabel + data/lovomraader.json
mfkn-graph lovomraader --uden-overlap   # kun antal og nyeste dato (31 kald)
```

Tabellen viser for hvert lovområde: antal afgørelser, dato for nyeste afgørelse og overlap
(∩) med hvert af de fire nuværende områder. Overlappet tælles via AND-søgning. Højt overlap
betyder, at området allerede er delvist i grafen og vil koble godt. Lavt overlap og højt antal
betyder mange nye, selvstændige afgørelser, som koster mere og skal have egne emner.
Prisoverslag for trin 1: antal nye afgørelser × ca. $0,033 (Opus 5.5, batch).

## 6. Kørsel af bølge 1

Kodeændringerne er lavet (2026-12-12):

- `config.LOVOMRAADER` har de fire nye id'er; `config.BOELGE_1` lister dem.
- Nye emner i `extract/vocab.py`: "§ 8-tilladelse", "kortlægning (V1/V2)", "vandindvindingstilladelse",
  "§ 3-beskyttelse (registrering/tilstandsændring)" og "vandområdeplan/miljømål". De 13 fixtures får
  uændrede emner.
- `load` sletter nu en afgørelses gamle regex-relationer, før de genskabes. Ellers ville emner,
  som en ny udtræksversion ikke længere finder, blive hængende på de eksisterende afgørelser.
  Praksislagets relationer (`KLAGET_AF`, `Retsspoergsmaal` …) røres ikke.
- `analyse --lovomraade NAVN …` (eller `boelge-1`) afgrænser pilot og `--alle` til bestemte lovområder.
- MCP-filtret `lovomraade` forstår `jfl`, `vfl`, `§ 3` og `vandplan`.
- `scripts/cloud_setup.sh` scraper igen, hvis et lovområde i config mangler i grafen.

Kør på en maskine, der kan nå portalen (cloud-sessioner afvises af `mfkn.naevneneshus.dk`):

```
git pull
mfkn-graph lovomraader --uden-overlap   # 1. antal pr. lovområde (sanity check, valgfri)
mfkn-graph scrape                       # 2. henter kun nye; eksisterende afgørelser får nye lovområde-id'er flettet ind
mfkn-graph extract                      # 3. alle afgørelser (nye emner også på de gamle)
mfkn-graph stats                        # 4. tjek dækning af hjemmel, udfald, myndighed og emne pr. lovområde
mfkn-graph load                         # 5. idempotent; bevarer embeddings og praksislag
mfkn-graph embed                        # 6. kun afgørelser uden Tekstafsnit
mfkn-graph analyse --pilot 40 --lovomraade boelge-1            # 7. estimat
mfkn-graph analyse --pilot 40 --lovomraade boelge-1 --yes      #    pilot
mfkn-graph gennemgang                                           #    fagperson gennemgår data/llm/gennemgang.html
mfkn-graph analyse --alle --lovomraade boelge-1 [--yes]         # 8. resten af bølge 1
mfkn-graph klagertyper
mfkn-graph praksislinjer [--yes]        # 9. trin 2 på tværs, så eksisterende linjer får de nye afgørelser med
mfkn-graph load-praksis
```

Stop efter trin 4, hvis dækningen for de nye lovområder er markant lavere end for de gamle (fx udfald
under 90 % for afgørelser fra 2016 og frem). Så skal mønstrene i `extract/` udvides med eksempler fra
de nye områder, før der loades og betales for LLM-analyse.
