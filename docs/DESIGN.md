# Design: Grafdatabase over MFKN-afgørelser

Status: v1 (godkendt til byg) · Dato: 2026-12-04

## 1. Formål

Opbyg en grafdatabase over Miljø- og Fødevareklagenævnets (MFKN) publicerede afgørelser
fra <https://mfkn.naevneneshus.dk>. Oprindeligt fire lovområder (tabellen); bølge 1 (dec. 2026) tilføjer
Jordforureningsloven, Vandforsyningsloven, NBL – beskyttede naturtyper og Miljømålsloven og
vandplanlægningsloven, se [UDVIDELSE.md](UDVIDELSE.md). Scope styres af `config.LOVOMRAADER`.

| Lovområde (portalens navn)               | Portal-id                              | Antal (dec. 2026) |
|------------------------------------------|----------------------------------------|------------------:|
| Havmiljøloven                            | `87a6b34d-e6de-4ab9-b787-7884b4ccbd4d` |    44 |
| Miljøbeskyttelsesloven                   | `b87c174f-b78f-4a71-8344-f9049566f3fb` | 2.700 |
| Miljøvurdering af konkrete projekter     | `36c77223-f646-4aee-823a-095f84e979d6` |   885 |
| Miljøvurdering af planer og programmer   | `8aff4a0d-edca-4ec5-848a-50b5ca224938` |   233 |

En afgørelse kan have flere lovområder, så der er ca. 3.800 unikke afgørelser (1994 → i dag;
de ældste er Naturklagenævnets "orienterer"-resuméer).

Grafen skal kunne besvare spørgsmål som:

- Hvilke paragraffer er hjemmel/hyppigst citeret inden for et lovområde, og hvordan udvikler det sig over tid?
- Hvor ofte ophæves/hjemvises en given myndigheds afgørelser (fx kommuner vs. Miljøstyrelsen)?
- Hvilke afgørelser citerer en bestemt EU-dom (fx C-461/13 Weser) eller et direktiv?
- Hvilke afgørelser vedrører et bestemt Natura 2000-område eller vandområde?
- Hvilke tidligere nævnsafgørelser henviser en afgørelse til (citationsnetværk)?
- Fuldtekstsøgning kombineret med grafnavigation.

## 2. Kilde: portalens API

Portalen er en Angular-SPA med et åbent JSON-API (ingen auth). Relevante endpoints:

- `GET /api/sitesettings` → lovområder (`topics: [{id,title}]`).
- `POST /api/search` med body
  ```json
  {"categories":[{"id":"<uuid>","title":"<navn>"}],"query":"","sort":"Descending",
   "types":["ruling"],"skip":0,"size":100}
  ```
  → `{totalCount, categoryCounts, publications:[...]}`. Flere kategorier i samme kald er **AND**,
  så hvert lovområde hentes separat og dedupliceres på `id`. `size=100` tager ~7 s; svaret
  indeholder hele `body` (HTML), så detail-kald er unødvendige.
- `GET /api/publication/{id}` → samme felter som i søgeresultatet (bruges kun til enkeltopdatering).
- Offentlig URL til en afgørelse: `https://mfkn.naevneneshus.dk/afgoerelse/{id}`.

Felter pr. publication: `id, type, categories[], jnr[], title, abstract, published_date, date,
is_board_ruling, is_brought_to_court, is_principle_ruling, authority, body (HTML), attachments,
documents, links`.

Høflighed: én request ad gangen, ≥1 s pause, retry med backoff, `User-Agent: mfkn-graph/0.1`.
Ingen robots.txt (SPA-fallback). Personnavne/adresser er allerede pseudonymiseret i kilden
(`[Adresse1]`, `[Matrikelnummer1]`).

## 3. Arkitektur

```
 ┌──────────┐   data/raw/*.json   ┌─────────┐  data/extracted/*.json  ┌─────────┐   Neo4j
 │ scrape   │ ──────────────────▶ │ extract │ ──────────────────────▶ │  load   │ ─────────▶ (graf)
 └──────────┘  (1 fil pr. afg.)   └─────────┘   (kontrakt, §5)        └─────────┘
                                    parse (HTML→tekst, afsnit, fodnoter)    + export CSV
```

Python-pakke `mfkn_graph` (Python ≥3.11) med CLI `mfkn-graph`:

| Kommando                         | Modul                         | Output |
|----------------------------------|-------------------------------|--------|
| `mfkn-graph scrape [--full]`     | `scrape.py`                   | `data/raw/{id}.json` (rå API-objekt + `_lovomraade_ids`, `_hentet`) |
| `mfkn-graph extract`             | `parse.py`, `extract/*.py`, `pipeline.py` | `data/extracted/{id}.json` (kontrakt §5) |
| `mfkn-graph load [--uri ...]`    | `graph/load_neo4j.py`         | Neo4j-database (idempotent MERGE) |
| `mfkn-graph export-csv`          | `graph/export_csv.py`         | `data/csv/` til `neo4j-admin database import` |
| `mfkn-graph stats`               | `report.py`                   | dækningsrapport (hvor mange afgørelser fik hjemmel, udfald, myndighed …) |

Trinene er adskilt af filer på disk, så hvert trin kan køres/testes isoleret, og så
udtræk kan forbedres og genkøres uden ny scraping. `data/` er git-ignoreret.

Inkrementel opdatering: `scrape` sorterer `Descending` på dato og stopper pr. lovområde, når en
hel side kun indeholder kendte id'er (medmindre `--full`).

Database: **Neo4j 5 Community** (Cypher, fuldtekstindeks, Bloom/Browser til visualisering).
Lokalt via `docker-compose.yml`; alternativt Neo4j Desktop/Aura. Loader bruger den officielle
`neo4j`-driver med `UNWIND $rows … MERGE` i batches.

## 4. Grafmodel

### 4.1 Noder

| Label             | Nøgle (unik)   | Vigtige properties |
|-------------------|----------------|--------------------|
| `Afgoerelse`      | `id`           | `titel, dato (date), publiceret (datetime), jnr [str], url, udsteder` (råt navn), `udsteder_kode` (`MFKN`/`NMKN`/`NKN`/`MKN`), `resume, tekst` (ren tekst), `er_naevnsafgoerelse, indbragt_for_domstol, er_principafgoerelse, klagegebyr_tilbagebetales, afgjort_af` (`formanden`/`naevnet`/null), `har_bilag`, `aar` |
| `Lovomraade`      | `id` (`navn` unik) | `navn` |
| `Retsakt`         | `key`          | `navn, type` (`lov`/`bekendtgoerelse`/`direktiv`/`forordning`/`konvention`/`andet`), `forkortelse` — den abstrakte retsakt, fx `miljøbeskyttelsesloven` (`MBL`), `habitatdirektivet` |
| `RetsaktUdgave`   | `key`          | `type` (`LBK`/`LOV`/`BEK`/`DIR`), `nummer, dato, titel` — konkret udgave fra fodnoter, fx "Lovbekendtgørelse nr. 5 af 3. januar 2023 om miljøbeskyttelse" |
| `Bestemmelse`     | `key`          | `retsakt_key, paragraf` (fx `24 a`), `label` (fx `miljøbeskyttelsesloven § 24 a`) — **paragrafniveau**; stk./nr. ligger på relationen |
| `Myndighed`       | `key`          | `navn, type` (`kommune`/`styrelse`/`direktorat`/`region`/`amt`/`fredningsnaevn`/`ministerium`/`andet`) — den myndighed hvis afgørelse er påklaget |
| `Kommune`         | `navn`         | (geografisk tilknytning, fra titel/tekst "i X Kommune") |
| `Udfald`          | `navn`         | kontrolleret vokabular, §4.3 (`medhold_for_klager`, `kategori`: `realitet`/`formalitet`/`processuel`/`andet`) |
| `Emne`            | `navn`         | kontrolleret taksonomi (sagstype/aktivitet), §4.4 (`kategori`: `afgoerelsestype`/`aktivitet`) |
| `Dom`             | `key`          | `domstol` (`EU-Domstolen`/`Højesteret`/`Østre Landsret`/`Vestre Landsret`/`byret`/`ukendt`), `sagsnr, dato, navn, ufr` (fx `U.2015.123H`) |
| `ReferenceAfgoerelse` | `key`      | ekstern/uløst henvisning til anden nævnsafgørelse (`jnr`, `dato`, `udsteder`, `raw`); erstattes af kant til `Afgoerelse` når jnr kan løses |
| `Omraade`         | `key`          | `type` (`natura2000`/`habitatomraade`/`fuglebeskyttelsesomraade`/`ramsar`/`vandomraade`), `nr, navn` |
| `KlagerType`      | `navn`         | kontrolleret vokabular fra praksislaget (`nabo`/`forening`/`virksomhed`/`ansoeger`/`myndighed`/`borger`/`ukendt`) |

### 4.2 Relationer

| Relation | Fra → Til | Properties |
|----------|-----------|------------|
| `I_LOVOMRAADE` | Afgoerelse → Lovomraade | – |
| `HOVEDRETSAKT` | Lovomraade → Retsakt | – |
| `HAR_HJEMMEL` | Afgoerelse → Bestemmelse | `stk [str], nr [str], raw` — fra indledningen "har truffet afgørelse efter …" |
| `HENVISER_TIL` | Afgoerelse → Bestemmelse | `antal, stk [str], uddrag` — alle §-henvisninger i teksten (aggregeret pr. bestemmelse) |
| `HENVISER_TIL_RETSAKT` | Afgoerelse → Retsakt | `antal` — alle eksplicitte omtaler af retsakten i teksten |
| `ANVENDER_UDGAVE` | Afgoerelse → RetsaktUdgave | `fodnote` |
| `DEL_AF` | Bestemmelse → Retsakt | – |
| `UDGAVE_AF` | RetsaktUdgave → Retsakt | – (når titlen kan mappes) |
| `AFLOEST_AF` | Retsakt → Retsakt | `aar` — historisk lov-/retsaktsafløsning |
| `PAAKLAGET_AFGOERELSE_FRA` | Afgoerelse → Myndighed | `dato, datoer [str], emne, emner [str], antal` |
| `I_KOMMUNE` | Afgoerelse → Kommune | – |
| `ER_KOMMUNE` | Myndighed → Kommune | – (for `type=kommune`) |
| `HAR_UDFALD` | Afgoerelse → Udfald | `raw` |
| `HAR_EMNE` | Afgoerelse → Emne | `kilde` (`titel`/`tekst`) |
| `CITERER_DOM` | Afgoerelse → Dom | `praemis, uddrag` |
| `CITERER_AFGOERELSE` | Afgoerelse → Afgoerelse \| ReferenceAfgoerelse | `raw, uddrag` |
| `VEDROERER_OMRAADE` | Afgoerelse → Omraade | `uddrag` |
| `DEL_AF_OMRAADE` | Omraade → Omraade | – (habitat-/fuglebeskyttelses-/Ramsar-delområde → Natura 2000-område) |
| `KLAGET_AF` | Afgoerelse → KlagerType | `metode` (udfyldes af praksislaget) |

Alle udtrukne relationer bærer desuden `metode` (fx `regex/v1`) så senere LLM-baseret berigelse
kan skelnes og evalueres separat.

### 4.3 Udfald (kontrolleret vokabular)

Udledes primært af titlens indledning og sekundært af afgørelsesafsnittets verber
("stadfæster", "ophæver", "hjemviser", "giver ikke medhold", "afviser at realitetsbehandle" …).
En afgørelse kan have flere udfald (flere påklagede afgørelser).

`Stadfæstelse`, `Stadfæstelse med ændring`, `Ændring`, `Ophævelse`, `Ophævelse og hjemvisning`,
`Hjemvisning`, `Medhold`, `Ikke medhold`, `Delvist medhold`, `Afvisning`, `Afslag på opsættende virkning`,
`Opsættende virkning tillagt`, `Afslag på genoptagelse`, `Genoptagelse`, `Nægtelse`, `Ugyldighed`,
`Sagen henlagt/bortfaldet`, `Andet`.

Afledte properties på `Udfald`:
- `kategori`: `realitet` / `formalitet` / `processuel` / `andet`.
- `medhold_for_klager` (bool/null) — kun sat for realitetsudfald: ophævelse/hjemvisning/ændring/stadfæstelse med ændring/ugyldighed/medhold = `true`; stadfæstelse/ikke medhold = `false`; formalitet og processuelle delafgørelser (afvisning, opsættende virkning, genoptagelse, henlæggelse m.fl.) = `null`.

### 4.4 Emne-taksonomi (v1, keyword-baseret)

Regelbaseret (titel vægtes højest, derefter afgørelsesafsnittet). Startsæt — udvides datadrevet:

- **Afgørelsestype**: tilladelse, miljøgodkendelse, påbud, forbud, afslag, dispensation, screeningsafgørelse (ikke miljøvurderingspligt), § 25-tilladelse, miljøvurdering/miljørapport, ikke-omfattet-afgørelse, indirekte afgørelse, tilsyn/håndhævelse, lovliggørelse, aktindsigt.
- **Aktivitet/projekt**: klapning/havbundsmateriale, vindmøller, solcelleanlæg, husdyrbrug/biogas, spildevand/udledning, regnvandsbassin, jordforurening, affald, støj, lugt, grundvand/BNBO/pesticider, boring/brønd, råstofindvinding, vejanlæg, havn/kyst, lokalplan/kommuneplan, industri/virksomhed (listevirksomhed), skydebane/motorsport, tankanlæg/olie, slam, kemikalier.

Taksonomien ligger som data i `src/mfkn_graph/extract/vocab.py`, så den kan justeres uden kodeændring.

### 4.5 Normalisering af retsakter

- Genitiv/bøjning fjernes: `miljøbeskyttelseslovens` → `miljøbeskyttelsesloven`, `habitatbekendtgørelsens` → `habitatbekendtgørelsen`.
- Alias-tabel (`vocab.py`): `mbl` → miljøbeskyttelsesloven, `VVM-bekendtgørelsen`, `miljøvurderingsloven` (= "lov om miljøvurdering af planer og programmer og af konkrete projekter (VVM)"), `planloven`, `naturbeskyttelsesloven`, `havmiljøloven`, `husdyrbrugloven`, `vandforsyningsloven`, `jordforureningsloven`, `lov om Miljø- og Fødevareklagenævnet`, `forvaltningsloven`, `offentlighedsloven`, osv.
- Fodnote-titler mappes til abstrakt retsakt: "om miljøbeskyttelse" → miljøbeskyttelsesloven, "om miljøvurdering af planer og programmer og af konkrete projekter (VVM)" → miljøvurderingsloven, "om beskyttelse af havmiljøet" → havmiljøloven.
- EU: `Direktiv 2011/92/EU` (VVM-direktivet), `92/43/EØF` (habitatdirektivet), `2000/60/EF` (vandrammedirektivet), `2001/42/EF` (SMV-direktivet), `2010/75/EU` (IE-direktivet), `2008/56/EF` (havstrategidirektivet) — både nummer og kaldenavn mappes til samme `Retsakt.key`.
- `Bestemmelse.key = f"{retsakt_key} § {paragraf}"`, paragraf normaliseret (`24a` → `24 a`, `§§ 19 og 20` → to bestemmelser). Artikler i EU-retsakter: `artikel 6, stk. 3` → `habitatdirektivet art. 6`.

## 5. Datakontrakt: `data/extracted/{id}.json`

Defineret som dataclasses i `src/mfkn_graph/models.py` (eneste fælles grænseflade mellem
extract- og load-trin). Alle lister må være tomme; ukendte værdier er `null`.

```jsonc
{
  "schema_version": 1,
  "afgoerelse": {
    "id": "2fa99801-...", "titel": "...", "dato": "2025-11-14", "publiceret": "2025-11-27T13:54:00+00:00",
    "jnr": ["23/04985"], "url": "https://mfkn.naevneneshus.dk/afgoerelse/2fa99801-...",
    "udsteder": "Miljø og Fødevareklagenævnet", "lovomraader": [{"id": "87a6...", "navn": "Havmiljøloven"}],
    "resume": "", "tekst": "<ren tekst>",
    "er_naevnsafgoerelse": false, "indbragt_for_domstol": false, "er_principafgoerelse": null,
    "klagegebyr_tilbagebetales": true, "afgjort_af": "formanden"
  },
  "hjemmel":      [{"retsakt_key": "havmiljøloven", "paragraf": "26", "stk": null, "nr": null, "raw": "havmiljølovens § 26"}],
  "bestemmelser": [{"retsakt_key": "havmiljøloven", "paragraf": "26", "stk": ["1"], "antal": 4, "uddrag": "..."}],
  "retsakter":    [{"key": "vandrammedirektivet", "navn": "Vandrammedirektivet", "type": "direktiv", "antal": 7}],
  "udgaver":      [{"key": "BEK-516-2020", "type": "BEK", "nummer": "516", "dato": "2020-04-23",
                    "titel": "om bypass, nyttiggørelse og klapning af optaget havbundsmateriale",
                    "retsakt_key": "klapbekendtgørelsen", "fodnote": 14}],
  "paaklagede":   [{"myndighed": {"key": "miljøstyrelsen", "navn": "Miljøstyrelsen", "type": "styrelse"},
                    "dato": "2023-02-15", "emne": "tilladelse til klapning af oprensningsmateriale ..."}],
  "udfald":       [{"navn": "Ophævelse og hjemvisning", "raw": "ophæver ... og hjemviser"}],
  "emner":        [{"navn": "klapning/havbundsmateriale", "kilde": "titel"}],
  "domme":        [{"key": "EU:C-461/13", "domstol": "EU-Domstolen", "sagsnr": "C-461/13", "dato": "2015-07-01",
                    "navn": "Weser", "ufr": null, "praemis": "50 og 69", "uddrag": "..."}],
  "afgoerelsesreferencer": [{"key": "jnr:18/05061", "jnr": "18/05061", "dato": null, "udsteder": "MFKN", "raw": "...", "uddrag": "..."}],
  "omraader":     [{"key": "natura2000:162", "type": "natura2000", "nr": "162", "navn": "Skælskør Fjord og havet og kysten mellem Agersø og Glænø", "uddrag": "..."}],
  "kommuner":     ["Slagelse"],
  "metode": "regex/v1"
}
```

Afgørelsesreferencer løses til `Afgoerelse`-noder i load-trinnet ved opslag af `jnr` på tværs
af hele korpus (index `Afgoerelse.jnr`). Uløste bliver `ReferenceAfgoerelse`.

## 6. Udtræksstrategi (regex/v1)

Moderne afgørelser (ca. 2016→) følger en fast skabelon, som udnyttes:

1. **Indledning**: "Miljø- og Fødevareklagenævnet har truffet afgørelse efter `<hjemmel>`." → `hjemmel`.
2. **Afgørelsesafsnit**: "Miljø- og Fødevareklagenævnet `<verbum>` `<Myndighed>`s afgørelse af `<dato>` om `<emne>`" → `udfald`, `paaklagede`.
3. "Det indbetalte klagegebyr tilbagebetales (ikke)." → `klagegebyr_tilbagebetales`.
4. "Afgørelsen er truffet af formanden på nævnets vegne" → `afgjort_af`.
5. **Fodnoter** (`[n] …` sidst i teksten, HTML `_ftn`-ankre) → `udgaver`, `domme`, EU-retsakter.
6. **Brødtekst**: alle `§`-henvisninger med nærmeste foregående retsaktnavn (vindue på samme sætning; "samme lovs §", "jf. § X" arver seneste retsakt), Natura 2000-/H-/F-numre, vandområder, "i X Kommune", jnr-mønstre (`\d{2}/\d{5}`, `NMK-…`, `MAD …`), EU-sager (`C-\d+/\d{2}`), UfR (`U\.?\s?\d{4}\.\d+\s?[HØV]`).

Ældre NKN/MKN-resuméer (før ca. 2011) mangler skabelonen; her udfyldes hvad mønstrene giver,
resten er `null`. `mfkn-graph stats` rapporterer dækning pr. felt og pr. årti.

Kvalitetssikring: pytest med fixtures (`tests/fixtures/sample_rulings.json`, 13 rigtige afgørelser
på tværs af lovområder og årtier) + håndannoterede forventninger for nøglefelter.

### Senere (v2, ikke i scope nu)

LLM-berigelse (Claude, struktureret output) til felter regex ikke fanger godt: retsspørgsmål,
klagers type (nabo/forening/virksomhed), projektets art, nævnets centrale begrundelse. Skrives
som ekstra relationer med `metode: "llm/<model>"`, så v1-grafen er uændret.

## 7. Neo4j-skema

Det samlede skema for både kernegraf, semantisk søgning (`Tekstafsnit`, `Meta`) og
praksis-laget (`KlagerType`, `Retsspoergsmaal`, `Praksislinje`) ligger i
`src/mfkn_graph/graph/schema.cypher` (én sandhedskilde):

```cypher
CREATE CONSTRAINT afg_id IF NOT EXISTS FOR (n:Afgoerelse) REQUIRE n.id IS UNIQUE;
-- tilsvarende unikke constraints for Lovomraade.id/navn, Retsakt.key, RetsaktUdgave.key,
-- Bestemmelse.key, Myndighed.key, Kommune.navn, Udfald.navn, Emne.navn, Dom.key,
-- ReferenceAfgoerelse.key, Omraade.key, KlagerType.navn, Tekstafsnit.id,
-- Retsspoergsmaal.id, Praksislinje.id og Meta.key
CREATE INDEX afg_dato IF NOT EXISTS FOR (n:Afgoerelse) ON (n.dato);
CREATE INDEX afg_udsteder_kode IF NOT EXISTS FOR (n:Afgoerelse) ON (n.udsteder_kode);
CREATE FULLTEXT INDEX afg_tekst IF NOT EXISTS FOR (n:Afgoerelse) ON EACH [n.titel, n.tekst]
  OPTIONS {indexConfig: {`fulltext.analyzer`: 'danish'}};
-- dertil range-indekser på bl.a. Dom.ufr, Omraade.type, Udfald.kategori, Emne.kategori,
-- Tekstafsnit.(afgoerelse_id, sektionstype), Retsspoergsmaal og Praksislinje samt danske
-- fulltext-indekser på Tekstafsnit, Retsspoergsmaal og Praksislinje.
```

Loader-rækkefølge: constraints & indekser → stamnoder (`Lovomraade`, `Udfald`, `Emne`) →
`Afgoerelse` → øvrige noder og relationer pr. type (inkl. `HOVEDRETSAKT`, `AFLOEST_AF` og
`DEL_AF_OMRAADE`) → løsning og opgradering af `ReferenceAfgoerelse` → `CITERER_AFGOERELSE`
via jnr. Hele load er som standard idempotent (`MERGE`) uden at slette embeddings/LLM-lag;
`--reset` sletter databasen først.

## 8. Repo-struktur

```
pyproject.toml          # pakke + CLI-entrypoint, deps: httpx, selectolax, neo4j, pytest
docker-compose.yml      # neo4j:5-community, porte 7474/7687, auth neo4j/mfknmfkn
src/mfkn_graph/
  cli.py  config.py  models.py  scrape.py  parse.py  pipeline.py  report.py
  extract/ __init__.py vocab.py law_vocab.py laws.py refs.py authority.py outcome.py topics.py areas.py
  graph/   schema.cypher load_neo4j.py export_csv.py
queries/                # eksempel-Cypher (*.cypher) med kommentarer
tests/                  # pytest; fixtures/sample_rulings.json
docs/DESIGN.md
```

## 9. Byggeplan (subagenter)

| Fase | Opgave | Ejer |
|------|--------|------|
| 0 | Skelet, `models.py` (kontrakt), pyproject, fixtures, dette dokument | hovedagent |
| 1a | `scrape.py` + fuld høst af data | Sonnet-agent A |
| 1b | `extract/law_vocab.py`, `extract/laws.py`, `extract/refs.py` (retsakter, §, udgaver, domme, afgørelsesreferencer); `parse.py` leveres af fase 0 | Sonnet-agent B |
| 1c | `extract/authority.py, outcome.py, topics.py, areas.py, vocab.py` (myndighed, udfald, emner, områder, kommuner, gebyr, afgjort af) | Sonnet-agent C |
| 1d | `graph/*` (schema, loader, CSV-export), docker-compose, `queries/`, test mod rigtig Neo4j | Sonnet-agent D |
| 2 | `pipeline.py`, `cli.py`, `report.py`; kør hele kæden på fuldt korpus, dækningsrapport, rettelser | hovedagent |
| 3 | Review, README, commit/push | hovedagent |

Agenterne arbejder i disjunkte filer; kun hovedagenten committer.
