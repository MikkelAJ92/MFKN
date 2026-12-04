# Opsætning af MCP-værktøjet `mfkn-praksis`

Denne guide kobler MFKN-grafen til **Claude Desktop** (og/eller **Claude Code**) på Windows,
så du kan stille spørgsmål som *"Find praksis for screening af solcelleanlæg, hvor kommunens
afgørelse blev ophævet"* og få svar med jnr, dato og link til afgørelserne.

Tidsforbrug: ca. 10 minutter, hvis Neo4j-databasen allerede kører.

```
Claude Desktop ──(MCP)──▶ mfkn-graph-mcp.exe ──(bolt)──▶ Neo4j (lokal, port 7687)
```

---

## Trin 0 – Forudsætninger

| Skal være på plads | Tjek |
|---|---|
| Repoet er klonet til `C:\Users\<dig>\MFKN` | `cd $HOME\MFKN` virker |
| Python-miljøet `.venv` findes | `.\.venv\Scripts\python --version` viser ≥ 3.11 |
| Neo4j kører med MFKN-grafen (Neo4j Desktop fra dump, eller `docker compose up -d` + `mfkn-graph all`) | <http://localhost:7474> → `MATCH (a:Afgoerelse) RETURN count(a)` giver ca. 3.809 |
| Claude Desktop er installeret og du er logget ind | – |

> Kun **én** Neo4j må køre på port 7687 ad gangen (Docker *eller* Neo4j Desktop).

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
{'antal_afgoerelser': 3809, 'afgjorte': 2526, 'medhold_for_klager': 947, 'medhold_andel_pct': 37.5}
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
   `mfkn-praksis` skal stå der med 9 værktøjer. Under **Settings → Developer** skal den stå som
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

Første gang spørger Claude om lov til at bruge værktøjerne – vælg **Allow always** for
`mfkn-praksis` (de kan kun læse fra databasen).

### De 9 værktøjer

| Værktøj | Bruges til |
|---|---|
| `soeg_afgoerelser` | Fuldtekst + filtre (lovområde, emne, udfald, myndighed, kommune, periode) |
| `lignende_sager` | "Sager der ligner min" – semantisk søgning i nævnets begrundelser |
| `hent_afgoerelse` | Én afgørelse: hjemmel, udfald, domme, relationer; tekst evt. sektionsvis |
| `praksis_for_bestemmelse` | Fx "mbl § 24 a": udvikling over tid, udfald, nøgleafgørelser |
| `relaterede_afgoerelser` | Citerer / citeres af / samme hjemmel og emne |
| `praksis_for_omraade` | Afgørelser om et Natura 2000-/habitat-/vandområde |
| `statistik` | Optællinger og medholdsandel pr. udfald, myndighed, emne, år … |
| `citerede_domme` | EU- og danske domme, og hvilke afgørelser der bruger dem |
| `vokabular` | Gyldige filterværdier (emner, udfald, lovområder …) |

> **Semantisk søgning** (`lignende_sager`) kræver tekstafsnit med embeddings i databasen.
> Har du importeret den første dump (uden embeddings), falder værktøjet tilbage til fuldtekst og
> skriver det i svaret. Kør `mfkn-graph embed` én gang (henter en lokal sprogmodel første gang
> og tager ca. 20-40 min. på en bærbar), eller importér den nye dump med embeddings.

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
| `lignende_sager` siger "faldt tilbage til fuldtekst" | Ingen embeddings i databasen – se boksen om semantisk søgning ovenfor. |
| Svar uden links/jnr | Bed Claude om at citere jnr, dato og url – værktøjerne returnerer altid disse felter. |

## Godt at vide

- Værktøjet **kan kun læse** fra grafen (read-only forbindelse, ingen fri Cypher).
- Metadata (hjemmel, udfald, myndighed, emner) er **regex-udtrukket** og kan indeholde fejl –
  læs altid selve afgørelsen (linket) før du bruger den juridisk.
- Medholdsandele tæller kun afgørelser med et afgjort udfald (afvisninger tæller ikke med).
- Opdatering med nye afgørelser: `mfkn-graph all` (henter kun nye, genopbygger grafen og
  embedder nye afgørelser). Genstart ikke nødvendig for Claude.
