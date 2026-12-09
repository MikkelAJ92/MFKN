# Opsætning af MCP-værktøjet `mfkn-praksis`

Denne guide kobler MFKN-grafen til **Claude Desktop** (og/eller **Claude Code**) på Windows,
så du kan stille spørgsmål som *"Find praksis for screening af solcelleanlæg, hvor kommunens
afgørelse blev ophævet"* og få svar med jnr, dato og link til afgørelserne.

Tidsforbrug: ca. 10 minutter, hvis Neo4j-databasen allerede kører (ellers ca. 10 minutter mere til at hente og
importere databasen, se trin 0b).

**Nyt i december 2026:** databasen indeholder nu også nævnets praksis som maskinlavede *praksislinjer* (med
kvalitetskontrol), analyser af alle afgørelser og principielle afgørelser, og værktøjet har 14 værktøjer. Har du en
ældre database, så hent den nye dump (trin 0b) og opdatér koden (trin 1).

```
Claude Desktop ──(MCP)──▶ mfkn-graph-mcp.exe ──(bolt)──▶ Neo4j (lokal, port 7687)
```

---

## Trin 0 – Forudsætninger

| Skal være på plads | Tjek |
|---|---|
| Repoet er klonet til `C:\Users\<dig>\MFKN` | `cd $HOME\MFKN` virker |
| Python-miljøet `.venv` findes | `.\.venv\Scripts\python --version` viser ≥ 3.11 |
| Neo4j kører med MFKN-grafen (Neo4j Desktop fra dump, se trin 0b) | <http://localhost:7474> → `MATCH (p:Praksislinje) RETURN count(p)` giver ca. 4.300 (ældre dump: 0) |
| Claude Desktop er installeret og du er logget ind | – |

> Kun **én** Neo4j må køre på port 7687 ad gangen (Docker *eller* Neo4j Desktop).

## Trin 0b – Hent og importér databasen (dump)

Den færdige database ligger som en dump på branchen `data-dump` i repoet. Den indeholder alt: afgørelser, tekstafsnit
med embeddings til semantisk søgning, analyser, retsspørgsmål, praksislinjer med kvalitetskontrol og principielle
afgørelser. Du skal ikke køre `mfkn-graph all`, `embed` eller noget med Claude API.

1. Hent og saml dumpen (ca. 1,2 GB, typisk et par minutter; scriptet tjekker kontrolsummer):

   ```powershell
   cd $HOME\MFKN
   git pull
   .\.venv\Scripts\python scripts\hent_dump.py
   ```

   Resultatet er `dump\neo4j.dump`.
2. I **Neo4j Desktop** (version 5.26 eller nyere): stop den gamle MFKN-database, hvis du har en. Åbn projektet →
   **Add → File** → vælg `dump\neo4j.dump` → klik **…** ud for filen → **Import dump into existing DBMS** (vælg din
   MFKN-DBMS; det overskriver den) eller **Create new DBMS from dump** (giv den password `mfknmfkn`).
3. Start databasen og tjek i <http://localhost:7474>: `MATCH (p:Praksislinje) RETURN count(p)` giver ca. 4.300.
4. Genstart Claude Desktop (Quit og åbn igen), så værktøjet forbinder på ny.

Kører du Neo4j uden Desktop (Linux/macOS/cloud), gør `bash scripts/hent_data.sh` det hele.

---

## Trin 1 – Opdatér koden og installér værktøjet

Åbn PowerShell:

```powershell
cd $HOME\MFKN
git pull
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
.\.venv\Scripts\Activate.ps1
pip install -e .
```

Det installerer bl.a. programmet `mfkn-graph-mcp.exe` i `.venv\Scripts\`. Find den fulde sti
(du skal bruge den i trin 3):

```powershell
(Resolve-Path .\.venv\Scripts\mfkn-graph-mcp.exe).Path
```

Typisk: `C:\Users\MIAJ\MFKN\.venv\Scripts\mfkn-graph-mcp.exe`

---

## Trin 2 – Test forbindelsen til grafen (før Claude)

```powershell
python -c "from mfkn_graph.tools import queries as q; print(q.statistik('lovomraade')['total'])"
```

Forventet output (ca.):

```
{'antal_afgoerelser': 3813, 'afgjorte': ..., 'medhold_for_klager': ..., 'medhold_andel_pct': ...}
```

Og datagrundlaget (nyeste afgørelse, antal praksislinjer og hvor mange der er kontrolleret):

```powershell
python -c "from mfkn_graph.tools import queries as q; d=q.om_datagrundlag(); print(d['periode'], d['praksislinjer'], d['praksislinjer_kontrolleret'])"
```

Får du **"Kan ikke forbinde til Neo4j på …"**: Neo4j kører ikke, eller password/database er forkert
→ se [Fejlfinding](#fejlfinding). Gå ikke videre før dette virker.

---

## Trin 3 – Tilføj værktøjet i Claude Desktop

1. Åbn Claude Desktop → **Settings** (Indstillinger) → **Developer** → **Edit Config**.
   Det åbner (eller viser) filen `claude_desktop_config.json`.
2. Indsæt følgende – ret stien til den du fandt i trin 1. **Bemærk dobbelte backslashes** `\\`:

```json
{
  "mcpServers": {
    "mfkn-praksis": {
      "command": "C:\\Users\\MIAJ\\MFKN\\.venv\\Scripts\\mfkn-graph-mcp.exe",
      "env": {
        "NEO4J_URI": "neo4j://localhost:7687",
        "NEO4J_USER": "neo4j",
        "NEO4J_PASSWORD": "mfknmfkn",
        "NEO4J_DATABASE": "neo4j"
      }
    }
  }
}
```

   Har filen allerede indhold (andre MCP-servere eller andre indstillinger), så tilføj kun
   `"mfkn-praksis": { … }`-blokken inde i den eksisterende `"mcpServers"` – og pas på kommaerne.

3. Gem filen og **genstart Claude Desktop helt** (højreklik på ikonet i proceslinjen → *Quit*,
   og åbn igen – det er ikke nok at lukke vinduet).

4. Tjek: i et nyt chatvindue, klik på værktøjs-/connector-ikonet (🔨 / "Search and tools") –
   `mfkn-praksis` skal stå der med 14 værktøjer. Under **Settings → Developer** skal den stå som
   *running*.

---

## Trin 4 – Prøv det

Start en ny samtale og spørg fx:

- *Hvilke lovområder og udfald findes i MFKN-databasen? Giv mig et overblik.*
- *Find praksis for screening af solcelleanlæg, hvor klager fik medhold. Citér jnr, dato og link.*
- *Hvordan har nævnet anvendt miljøbeskyttelseslovens § 42 om støj siden 2020?*
- *Hvor ofte ophæves Miljøstyrelsens klaptilladelser? Hvad er de typiske begrundelser?*
- *Hent afgørelse 23/04985 og opsummér nævnets begrundelse.*
- *Find sager der ligner: biogasanlæg, lugtgener, naboer klager over miljøgodkendelse.*
- *Hvad er nævnets praksis for naboers klageberettigelse efter mbl § 98? Angiv styrke og om linjen er kontrolleret.*
- *Hvilke principielle afgørelser findes om screening af husdyrbrug?*
- *Hvor ny er databasen?*

Første gang spørger Claude om lov til at bruge værktøjerne – vælg **Allow always** for
`mfkn-praksis` (de kan kun læse fra databasen).

### De 14 værktøjer

| Værktøj | Bruges til |
|---|---|
| `praksislinjer` | Nævnets praksis på et retsspørgsmål: styrke, aktualitet, ledende afgørelser, kontrolstatus |
| `hent_praksislinje` | Én praksislinje med alle underliggende udsagn, ordrette citater og afgørelser |
| `soeg_retsspoergsmaal` | Find hvor nævnet har taget stilling til noget, på tværs af sager |
| `principielle_afgoerelser` | De sager, nævnet selv bygger videre på |
| `soeg_afgoerelser` | Fuldtekst + filtre (lovområde, emne, udfald, myndighed, kommune, periode) |
| `lignende_sager` | "Sager der ligner min" – semantisk søgning i nævnets begrundelser |
| `hent_afgoerelse` | Én afgørelse: metadata, analyse, praksislinjer den indgår i, og teksten afsnit for afsnit |
| `relaterede_afgoerelser` | Citerer / citeres af / samme hjemmel og emne / ligner i indhold |
| `praksis_for_bestemmelse` | Fx "mbl § 24 a": udvikling over tid, udfald, nøgleafgørelser |
| `praksis_for_omraade` | Afgørelser om et Natura 2000-/habitat-/vandområde |
| `statistik` | Optællinger og medholdsandel pr. udfald, myndighed, emne, år … |
| `citerede_domme` | EU- og danske domme, og hvilke afgørelser der bruger dem |
| `vokabular` | Gyldige filterværdier (emner, udfald, lovområder …) |
| `om_datagrundlag` | Hvor ny databasen er, og hvor meget der er analyseret og kontrolleret |

Praksislinjer, analyser og principiel-markering er **lavet af en sprogmodel**. 80 praksislinjer er kontrolleret manuelt;
de har feltet `kontrol` (`kontrolleret_korrekt`, `kontrolleret_og_rettet` eller `kontrolleret_fejl_ikke_rettet`).
Claude er instrueret i at læse nævnets egen begrundelse, før det konkluderer, og at nævne datagrundlagets dato.

> **Semantisk søgning** (`lignende_sager`) kræver tekstafsnit med embeddings i databasen.
> Har du importeret en ældre dump uden embeddings, falder værktøjet tilbage til fuldtekst og
> skriver det i svaret. Importér den nye dump (trin 0b).

---

## Claude Code (valgfrit)

Samme værktøj kan bruges fra Claude Code i terminalen:

```powershell
claude mcp add mfkn-praksis -s user `
  -e NEO4J_URI=neo4j://localhost:7687 -e NEO4J_USER=neo4j -e NEO4J_PASSWORD=mfknmfkn `
  -- C:\Users\MIAJ\MFKN\.venv\Scripts\mfkn-graph-mcp.exe
```

Tjek med `claude mcp list` (skal vise `mfkn-praksis … ✓ Connected`), eller skriv `/mcp` inde i Claude Code.

---

## Fejlfinding

| Symptom | Løsning |
|---|---|
| `mfkn-praksis` vises ikke i Claude | JSON-fejl i config (komma, `\\`). Indsæt filens indhold i <https://jsonlint.com>. Genstart Claude helt (Quit). |
| Status *failed* under Settings → Developer | Klik på den for loggen. Logfiler: `%APPDATA%\Claude\logs\mcp-server-mfkn-praksis.log` (åbn med `notepad $env:APPDATA\Claude\logs\mcp-server-mfkn-praksis.log`). Typisk forkert sti til `.exe` – kør stien direkte i PowerShell for at se om den findes. |
| "Kan ikke forbinde til Neo4j på …" | Start databasen i Neo4j Desktop (eller `docker compose up -d`). Tjek at <http://localhost:7474> svarer. |
| "Authentication failure" | Password i config matcher ikke databasens. Ret `NEO4J_PASSWORD`. |
| "Database does not exist" / 0 afgørelser | Neo4j Desktop kan have importeret dumpen i en database med et andet navn. I <http://localhost:7474>: `SHOW DATABASES` → sæt `NEO4J_DATABASE` til det navn der indeholder grafen. |
| Port 7687 optaget | En anden Neo4j kører (fx Docker). `docker compose down` i MFKN-mappen, eller stop den anden instans. |
| `lignende_sager` siger "faldt tilbage til fuldtekst" | Ingen embeddings i databasen – importér den nye dump (trin 0b). |
| `praksislinjer` siger "endnu ikke indlæst" | Ældre dump uden praksistolkning – importér den nye dump (trin 0b). |
| "Kontrolsum passer ikke" i `hent_dump.py` | Download blev afbrudt; kør scriptet igen. |
| Neo4j Desktop vil ikke importere dumpen | Dumpen er lavet med Neo4j 5.26; opdatér Neo4j Desktop/DBMS til 5.26 eller nyere. |
| Svar uden links/jnr | Bed Claude om at citere jnr, dato og url – værktøjerne returnerer altid disse felter. |

## Godt at vide

- Værktøjet **kan kun læse** fra grafen (read-only forbindelse, ingen fri Cypher).
- Metadata (hjemmel, udfald, myndighed, emner) er **regex-udtrukket** og kan indeholde fejl –
  læs altid selve afgørelsen (linket) før du bruger den juridisk.
- Medholdsandele tæller kun afgørelser med et afgjort udfald (afvisninger tæller ikke med).
- Praksislinjer og analyser er synteser; citér altid de underliggende afgørelser og læs dem.
- Opdatering: hent den nyeste dump (trin 0b). Kør **ikke** selv `mfkn-graph all` eller `load` på en database med
  praksistolkning: `load` nulstiller grafen, og praksislinjer, principielle afgørelser og embeddings skal så indlæses
  igen (`load-praksis`, `principielle`, `embed`; se README). Genstart Claude efter import, så datoen i værktøjets
  instruktioner opdateres.
