"""MCP-server (stdio) der lader Claude besvare spørgsmål om Miljø- og Fødevareklagenævnets praksis
ud fra Neo4j-grafen. Tynd wrapper om `mfkn_graph.tools.queries` (ren Python, testbar uden MCP).

Start:  mfkn-graph-mcp          (Claude Desktop/Code starter den som stdio-proces)
Log:    kun til stderr — stdout er forbeholdt MCP-protokollen.
"""
from __future__ import annotations

import functools
import inspect
import json
import logging
import sys
from typing import Any

try:  # mcp 1.x
    from mcp.server.fastmcp import FastMCP
except ImportError:  # mcp 2.x omdøbte FastMCP til MCPServer
    from mcp.server.mcpserver import MCPServer as FastMCP  # type: ignore[no-redef]

try:
    from mcp.types import ToolAnnotations
except Exception:  # pragma: no cover
    ToolAnnotations = None  # type: ignore[assignment,misc]

from .tools import db, queries

logging.getLogger("neo4j.notifications").setLevel(logging.ERROR)
logging.basicConfig(stream=sys.stderr, level=logging.WARNING, format="[mfkn-praksis] %(levelname)s %(message)s")
log = logging.getLogger("mfkn-praksis")

INSTRUCTIONS = """\
Miljø- og Fødevareklagenævnets (MFKN) praksis i en grafdatabase: ca. 3.800 offentliggjorte afgørelser fra 1994 til
{nyeste} (miljøbeskyttelsesloven, miljøvurdering/VVM, husdyrbrug, havmiljø, natur m.fl.), hver med en maskinlavet
analyse, og ca. 3.500 maskinlavede praksislinjer, der samler nævnets udsagn om samme retsspørgsmål.

Arbejdsgang for et juridisk spørgsmål:
1. Praksis først: praksislinjer(bestemmelse/emne/tekst) giver overblikket med styrke (fast_praksis, begyndende,
   enkeltstaaende, uklar_modstridende), aktualitet og ledende afgørelser. hent_praksislinje(id) giver de underliggende
   udsagn opdelt i ledende/støttende/afvigende, med ordrette citater og afgørelserne.
2. Kilderne: hent_afgoerelse(jnr=..., afsnit="naevnets_vurdering") læser nævnets egen begrundelse. Gør det FØR du
   konkluderer: praksislinjer og analyser er SYNTESER, ikke nævnets ord. Er teksten længere end max_tegn, læs videre
   med fra_tegn=tekstdel.naeste_fra_tegn. hent_afgoerelse viser også de praksislinjer, afgørelsen indgår i, og dens rolle.
3. Bredden: soeg_retsspoergsmaal finder enkelte udsagn på tværs af sager; lignende_sager finder sager med samme faktum
   (hybrid semantisk + fuldtekst, med filtre);
   relaterede_afgoerelser følger citationer og sager, der ligner i indhold; principielle_afgoerelser giver de sager,
   nævnet selv bygger videre på; praksis_for_bestemmelse og statistik giver tal og fordelinger.
4. Svaret: citér ALTID afgørelser med journalnummer, dato og url, fx 'MFKN j.nr. 23/04985 af 14. nov. 2025
   (https://mfkn.naevneneshus.dk/afgoerelse/...)'. Opdigt aldrig afgørelser, jnr eller citater. Angiv praksislinjens
   styrke og 'kontrol'-status, og nævn datagrundlagets dato (om_datagrundlag), når du udtaler dig om gældende praksis.

Vigtigt om kvaliteten:
- Praksislinjer, analyser, retsspørgsmål og principiel-markering er lavet af en sprogmodel. Feltet 'kontrol' viser
  linjer, der er gennemgået manuelt: kontrolleret_korrekt, kontrolleret_og_rettet eller kontrolleret_fejl_ikke_rettet
  (brug med ekstra forsigtighed). Uden 'kontrol' er linjen ikke kontrolleret. citat_verificeret=false betyder, at
  citatet ikke kunne genfindes ordret i afgørelsen.
- Metadata (udfald, hjemmel, myndighed, emner, områder) er udtrukket automatisk og kan have fejl, især før ca. 2016.
  Tal fra statistik er optællinger i dette korpus, ikke officielle tal.
- Er du i tvivl om en filterværdi (lovområde, emne, udfald, retsakt, klagertype), så kald vokabular. Filtre matcher
  case-insensitivt på delstreng; ukendte værdier giver forslag.
- Mangler et resultat, så læs 'bemaerkning': den forklarer hvorfor og foreslår næste skridt.
"""

def _instruktioner(nyeste: str | None = None) -> str:
    return INSTRUCTIONS.format(nyeste=nyeste or "i dag")


mcp = FastMCP("mfkn-praksis", instructions=_instruktioner())


def _json(obj: Any) -> str:
    """Kompakt JSON (uden indrykning): spare ca. 25 % tokens i forhold til pretty-print."""
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"), default=str)


def _tool(fn):
    """Registrér som read-only MCP-værktøj. Funktionerne i tools.queries returnerer dicts; her serialiseres de til
    kompakt JSON-tekst, og uventede fejl bliver til en forklarende besked i stedet for en stacktrace."""

    @functools.wraps(fn)
    def wrapper(*args, **kwargs) -> str:
        try:
            return _json(fn(*args, **kwargs))
        except db.DatabaseError as e:
            return _json({"fejl": str(e), "resultater": []})
        except Exception as e:  # pragma: no cover - sikkerhedsnet
            log.exception("Uventet fejl i %s", fn.__name__)
            return _json({"fejl": f"Uventet fejl i {fn.__name__}: {type(e).__name__}: {e}", "resultater": []})

    wrapper.__signature__ = inspect.signature(fn).replace(return_annotation=str)  # type: ignore[attr-defined]
    wrapper.__annotations__ = {**fn.__annotations__, "return": str}
    kwargs: dict[str, Any] = {}
    if ToolAnnotations is not None:
        kwargs["annotations"] = ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True,
                                                openWorldHint=False)
    mcp.tool(**kwargs)(wrapper)
    return fn  # den rå funktion returneres, så den kan kaldes direkte som dict-funktion


@_tool
def soeg_afgoerelser(
    tekst: str | None = None,
    lovomraade: str | None = None,
    emne: str | None = None,
    udfald: str | None = None,
    myndighed: str | None = None,
    kommune: str | None = None,
    fra_dato: str | None = None,
    til_dato: str | None = None,
    limit: int = 10,
    klagertype: str | None = None,
) -> dict[str, Any]:
    """Søg i MFKN-afgørelser: fuldtekst (dansk stemming) kombineret med filtre. Brug til søgeord, fraser og
    afgrænsning på lovområde, emne, udfald, påklaget myndighed, kommune, klagertype og periode. Uden `tekst` returneres nyeste først.

    tekst: søgeord eller "frase i citationstegn"; AND/OR/NOT (store bogstaver) virker. Flere ord kræves alle (AND);
      giver det ingen hits, søges med OR. Bøjninger rammes, men ikke sammensætninger: skriv 'solcelle*' for
      solcelleanlæg/solcelleparker. Eksempel: tekst='"opsættende virkning" støj'.
    lovomraade: fx 'havmiljø', 'miljøbeskyttelsesloven', 'VVM' (= miljøvurdering af konkrete projekter), 'planer'.
    emne: fx 'støj', 'solcelle', 'klapning', 'screening', 'lugt', 'vindmøller' (se vokabular('emner')).
    udfald: fx 'ophævelse', 'stadfæstelse', 'hjemvisning', 'afvisning' eller 'medhold for klager' (samler alle
      udfald hvor klager fik medhold).
    myndighed: den påklagede myndighed, fx 'Miljøstyrelsen', 'Aarhus Kommune', 'Naturstyrelsen'.
    kommune: geografisk kommune, fx 'Slagelse'.
    klagertype: fx 'nabo', 'forening', 'virksomhed' (kræver indlæst praksistolkning; se vokabular('klagertyper')).
    fra_dato / til_dato: 'ÅÅÅÅ', 'ÅÅÅÅ-MM' eller 'ÅÅÅÅ-MM-DD'.
    limit: 1-50 (standard 10).
    Svaret har antal_i_alt, resultater[{id, jnr, dato, titel, udfald, paaklaget_myndighed, lovomraader, url, uddrag}]
    og evt. bemaerkning. Brug hent_afgoerelse for detaljer og nævnets begrundelse."""
    return queries.soeg_afgoerelser(tekst, lovomraade, emne, udfald, myndighed, kommune, fra_dato, til_dato, limit, klagertype)


@_tool
def lignende_sager(
    beskrivelse: str,
    lovomraade: str | None = None,
    fra_dato: str | None = None,
    kun_naevnets_vurdering: bool = False,
    limit: int = 10,
    emne: str | None = None,
    udfald: str | None = None,
    myndighed: str | None = None,
    til_dato: str | None = None,
) -> dict[str, Any]:
    """Find afgørelser der ligner en beskrevet sag (hybrid semantisk + fuldtekst søgning i afgørelsernes tekstafsnit).
    Brug når brugeren beskriver et faktum og vil have sammenlignelig praksis, fx 'biogasanlæg, lugtgener, nabo klager
    over miljøgodkendelse'. Giver bedre resultater end nøgleordssøgning når ordvalget kan afvige.

    beskrivelse: 1-3 sætninger om sagens faktum og retlige spørgsmål, på dansk.
    lovomraade / emne / udfald / myndighed / fra_dato / til_dato: valgfrie filtre som i soeg_afgoerelser.
    kun_naevnets_vurdering: false (standard, højere recall for faktumbeskrivelser) søger i alle afsnit inkl. klagen
      og sagens oplysninger; true begrænser til nævnets egen begrundelse.
    limit: 1-50 (standard 10).
    Returnerer afgørelser (samme felter som soeg_afgoerelser) med score og de bedst matchende afsnit som uddrag.
    Er semantisk søgning ikke tilgængelig, falder værktøjet tilbage til fuldtekst og siger det i 'bemaerkning'."""
    return queries.lignende_sager(beskrivelse, lovomraade, fra_dato, kun_naevnets_vurdering, limit, emne, udfald, myndighed, til_dato)


@_tool
def hent_afgoerelse(
    id: str | None = None,
    jnr: str | None = None,
    med_tekst: bool = False,
    afsnit: str | None = None,
    max_tegn: int = 9000,
    fra_tegn: int = 0,
    analyse: str = "kort",
) -> dict[str, Any]:
    """Hent én afgørelse: metadata (hjemmel, påklagede afgørelser, udfald, emner, områder, kommuner, citerede domme,
    citationer til/fra andre afgørelser, sektionsoversigt), den maskinlavede analyse, de praksislinjer afgørelsen indgår
    i (med rolle og kontrolstatus) og — hvis ønsket — selve teksten. Brug efter en søgning, og ALTID før du konkluderer
    noget juridisk.

    id: afgørelsens UUID (fra et søgeresultat) — ELLER jnr: journalnummer, fx '23/04985'.
    afsnit: hent kun ét afsnit af teksten: 'naevnets_vurdering' (nævnets bemærkninger og begrundelse — det vigtigste),
      'klagen', 'sagens_oplysninger', 'retsgrundlag', 'bemaerkninger' (parternes), eller en del af en overskrift.
    med_tekst: true henter hele teksten (afkortet til max_tegn); afsnit har forrang.
    max_tegn: maks. tekstlængde pr. kald (1.000-80.000, standard 9.000 ≈ 2.700 tokens).
    fra_tegn: læs videre i en lang tekst; brug tekstdel.naeste_fra_tegn fra forrige svar.
    analyse: 'kort' (standard: resumé, retsspørgsmål og praksisudsagn), 'fuld' (også svar, afgørende fakta og
      ordrette citater) eller 'ingen'.
    Eksempel: hent_afgoerelse(jnr='23/04985', afsnit='naevnets_vurdering')."""
    return queries.hent_afgoerelse(id, jnr, med_tekst, afsnit, max_tegn, fra_tegn, analyse)


@_tool
def praksis_for_bestemmelse(
    bestemmelse: str,
    som_hjemmel: bool = False,
    fra_dato: str | None = None,
    limit: int = 10,
    til_dato: str | None = None,
    emne: str | None = None,
    myndighed: str | None = None,
) -> dict[str, Any]:
    """Overblik over nævnets praksis for en lovbestemmelse: antal afgørelser pr. år, udfaldsfordeling, andel med
    medhold til klager samt nyeste og mest citerede afgørelser. Brug til 'hvordan er § X anvendt', 'hvor ofte ...'.

    bestemmelse: fritekst — 'mbl § 24 a', 'miljøbeskyttelseslovens § 24a', '§ 33 i miljøbeskyttelsesloven',
      'miljøvurderingsloven § 21', 'VVM § 21', 'habitatdirektivet artikel 6', 'havmiljøloven § 26'. Lovnavnet er
      påkrævet (aliaser: mbl, VVM, hml, nbl). Stk./nr. ignoreres (grafen er på paragrafniveau).
    som_hjemmel: true = kun afgørelser hvor bestemmelsen er afgørelsens hjemmel; false (standard) = også afgørelser
      der blot henviser til den i teksten.
    fra_dato / til_dato: 'ÅÅÅÅ' eller 'ÅÅÅÅ-MM-DD'. emne: afgræns til et emne (fx 'støj'). myndighed: påklaget myndighed.
    limit: 1-50 antal afgørelser i nyeste-listen (standard 10)."""
    return queries.praksis_for_bestemmelse(bestemmelse, som_hjemmel, fra_dato, limit, til_dato, emne, myndighed)


@_tool
def relaterede_afgoerelser(id: str | None = None, jnr: str | None = None, limit: int = 6) -> dict[str, Any]:
    """Find afgørelser der hænger sammen med en given afgørelse: dem den citerer, dem der citerer den, og dem der
    deler hjemmelsparagraffer, emner, Natura 2000-/vandområder eller EU-domme med den (rangeret efter overlap, hvor
    sjældne fællestræk vægter tungest), og 'ligner_i_indhold': sager, hvis tekst og retsspørgsmål ligner semantisk
    (med score). Brug til at følge en retlig linje frem og tilbage i tid og til at finde parallelle sager.

    id: afgørelsens UUID — ELLER jnr: journalnummer, fx '18/05071'.
    limit: 1-50 pr. liste (standard 6)."""
    return queries.relaterede_afgoerelser(id, jnr, limit)


@_tool
def praksis_for_omraade(
    omraade: str,
    limit: int = 10,
    fra_dato: str | None = None,
    til_dato: str | None = None,
) -> dict[str, Any]:
    """Afgørelser der vedrører et konkret beskyttet område: Natura 2000, habitatområde (H), fuglebeskyttelsesområde (F),
    Ramsar eller vandområde. Brug til 'hvad har nævnet afgjort om Vadehavet / Natura 2000 nr. 162 / vandområde 206'.

    omraade: 'Natura 2000 nr. 162', 'H143', 'F95', 'vandområde 206', 'Ramsar 27' eller (del af) navnet, fx 'Vadehavet'.
      Tilknyttede H-/F-/Ramsar-delområder medtages automatisk når DEL_AF_OMRAADE-koblingen er registreret i grafen.
    fra_dato / til_dato: 'ÅÅÅÅ' eller 'ÅÅÅÅ-MM-DD'. limit: 1-50 (standard 10).
    Nyeste først, med uddrag af det sted i teksten hvor området nævnes."""
    return queries.praksis_for_omraade(omraade, limit, fra_dato, til_dato)


@_tool
def statistik(
    dimension: str,
    tekst: str | None = None,
    lovomraade: str | None = None,
    emne: str | None = None,
    udfald: str | None = None,
    myndighed: str | None = None,
    kommune: str | None = None,
    fra_dato: str | None = None,
    til_dato: str | None = None,
    limit: int = 25,
) -> dict[str, Any]:
    """Optællinger over afgørelser, opdelt på en dimension, evt. afgrænset med de samme filtre som soeg_afgoerelser.
    Giver antal og andel hvor klager fik medhold (ophævelse/hjemvisning/ændring) af de afgjorte realitetssager. Brug til
    'hvor ofte ophæves ...', 'udvikling over tid', 'hvilke myndigheder får flest ophævelser'.

    dimension: 'udfald' | 'myndighedstype' (kommune, styrelse, amt ...) | 'myndighed' | 'emne' | 'lovomraade' | 'aar'
      | 'klagertype' (kræver indlæst praksistolkning).
    Filtre: tekst (fuldtekst), lovomraade, emne, udfald, myndighed, kommune, fra_dato, til_dato — som i soeg_afgoerelser.
    limit: maks. rækker (standard 25; 'aar' viser alle).
    Eksempel: statistik('udfald', myndighed='Miljøstyrelsen', emne='klapning').
    Afvisninger og processuelle afgørelser tæller ikke med i medhold-andelen. Tallene gælder dette korpus."""
    return queries.statistik(dimension, tekst, lovomraade, emne, udfald, myndighed, kommune, fra_dato, til_dato, limit)


@_tool
def vokabular(type: str = "lovomraader", limit: int = 50) -> dict[str, Any]:
    """List gyldige filterværdier med antal afgørelser, så du ikke gætter. Kald denne når et filter afvises eller du
    er i tvivl om hvad et lovområde/emne/udfald hedder.

    type: 'lovomraader' | 'emner' (med kategori) | 'udfald' (med medhold_for_klager og kategori) | 'myndighedstyper'
      | 'retsakter' (med forkortelse og nøgle til praksis_for_bestemmelse) | 'klagertyper' (hvis praksistolkning er indlæst).
    limit: maks. antal (standard 50)."""
    return queries.vokabular(type, limit)


@_tool
def citerede_domme(dom: str | None = None, limit: int = 10) -> dict[str, Any]:
    """EU-Domstolens og danske domstoles domme som nævnet citerer. Uden argument: de mest citerede domme. Med `dom`:
    afgørelserne der citerer netop den dom, med præmis og uddrag. Brug til 'hvordan bruger nævnet Weser-dommen'.

    dom: sagsnummer ('C-461/13', 'c 461/13'), kaldenavn ('Weser', 'Sweetman', 'Hjertemusling') eller UfR-henvisning.
    limit: 1-50 (standard 10)."""
    return queries.citerede_domme(dom, limit)


@_tool
def principielle_afgoerelser(
    lovomraade: str | None = None,
    emne: str | None = None,
    bestemmelse: str | None = None,
    niveau: str = "sandsynlig",
    fra_dato: str | None = None,
    til_dato: str | None = None,
    limit: int = 10,
    eksterne: bool = False,
) -> dict[str, Any]:
    """PRINCIPIELLE afgørelser: de sager, senere afgørelser bygger på. Rangeret efter hvor mange senere afgørelser der
    henviser til sagen, vægtet efter sammenhæng (som præcedens i nævnets begrundelse > uden klar kontekst > partsindlæg;
    henvisninger i samme sagsforløb tæller ikke), plus om sagen er afgjort af nævnet frem for formanden alene. Brug til
    'hvad er de ledende afgørelser om screening', 'principielle sager om støj fra vindmøller', 'hvilke afgørelser
    henviser nævnet oftest til'. Hvert resultat har begrundelse, centrale retsspørgsmål og nyeste brug som præcedens.

    lovomraade, emne: se vokabular(). bestemmelse: fritekst som i praksis_for_bestemmelse ('mbl § 98').
    niveau: 'principiel' (kun de stærkeste) | 'sandsynlig' (standard: principielle + sandsynlige) | 'mulig' (alle).
    fra_dato/til_dato: afgørelsens dato. limit: 1-50 (standard 10).
    eksterne=True: i stedet sager, der ofte henvises til, men som ikke selv findes i grafen (fx ældre, upublicerede)."""
    return queries.principielle_afgoerelser(lovomraade, emne, bestemmelse, niveau, fra_dato, til_dato, limit, eksterne)


@_tool
def praksislinjer(
    bestemmelse: str | None = None,
    emne: str | None = None,
    tekst: str | None = None,
    styrke: str | None = None,
    limit: int = 10,
    aktualitet: str | None = None,
    kun_kontrollerede: bool = False,
) -> dict[str, Any]:
    """Nævnets PRAKSIS på et retsspørgsmål: maskinlavede praksislinjer (synteser af mange afgørelser) med styrke,
    aktualitet, evt. QA-kontrolstatus, ledende afgørelser og kildehenvisninger. Brug til 'hvad er nævnets praksis for
    naboers klageberettigelse efter mbl § 98', 'hvordan vurderes kumulation i screeningssager', 'er praksis ændret'.
    Giver det mest overblik; gå derefter til hent_praksislinje for citater og afgørelser.

    bestemmelse: fritekst som i praksis_for_bestemmelse ('mbl § 98', 'miljøvurderingsloven bilag 6').
    emne: fx 'støj', 'screening' (se vokabular('emner')). tekst: beskrivelse/søgeord (semantisk + fuldtekst).
    styrke: 'fast_praksis' | 'begyndende' | 'enkeltstaaende' | 'uklar_modstridende'.
    aktualitet: 'gaeldende' | 'usikker' | 'forladt' (praksislinjens vurderede aktualitet).
    limit: 1-50 (standard 10). kun_kontrollerede: true = kun linjer, der er gennemgået manuelt.
    Hver linje kan have 'kontrol' {status, vurdering, dato}: kontrolleret_korrekt, kontrolleret_og_rettet eller
    kontrolleret_fejl_ikke_rettet. Uden 'kontrol' er linjen ikke kontrolleret.
    Svaret er SYNTESER lavet af en sprogmodel: citér de underliggende afgørelser og læs dem før juridisk brug."""
    return queries.praksislinjer(bestemmelse, emne, tekst, styrke, limit, aktualitet=aktualitet,
                                 kun_kontrollerede=kun_kontrollerede)


@_tool
def hent_praksislinje(id: str, max_udsagn: int = 15) -> dict[str, Any]:
    """Én praksislinje fuldt ud: gældende praksis, udvikling, og alle underliggende retsspørgsmål opdelt i ledende /
    støttende / afvigende — hver med praksisudsagn, ordret citat (citat_verificeret), afgørende fakta og afgørelsen
    (jnr, dato, udfald, url). Brug efter praksislinjer for at kunne citere kilderne.

    Har linjen 'kontrol', er den gennemgået manuelt; 'kontrol.begrundelse' og 'rettede_felter' forklarer hvordan.
    id: praksislinjens id fra praksislinjer(...). max_udsagn: maks. udsagn pr. rolle (1-60, standard 15)."""
    return queries.hent_praksislinje(id, max_udsagn)


@_tool
def soeg_retsspoergsmaal(
    tekst: str | None = None,
    bestemmelse: str | None = None,
    type: str | None = None,
    fra_dato: str | None = None,
    til_dato: str | None = None,
    udfald: str | None = None,
    vaegt: str | None = None,
    kun_verificerede: bool = False,
    limit: int = 10,
    emne: str | None = None,
    lovomraade: str | None = None,
    myndighed: str | None = None,
    klagertype: str | None = None,
) -> dict[str, Any]:
    """Søg (semantisk + fuldtekst) i de enkelte retsspørgsmål og praksisudsagn udtrukket fra afgørelserne — maskinlavet.
    Brug til 'find hvor nævnet har taget stilling til X' på tværs af sager, med filtre. Hvert resultat har spørgsmål,
    praksisudsagn, svar, ordret citat og afgørelsen (jnr, dato, url).

    tekst: spørgsmål eller emne i fritekst. bestemmelse: fx 'mbl § 33'. type: 'materiel_fortolkning' | 'skoen' | 'proces'
    | 'formalitet' | 'bevis_oplysning' | 'eu_ret'. fra_dato/til_dato: 'ÅÅÅÅ' eller 'ÅÅÅÅ-MM-DD'. udfald/emne/lovomraade/
    myndighed/klagertype: som i soeg_afgoerelser. vaegt: 'central' | 'supplerende'. kun_verificerede: true = kun udsagn
    hvis citat er genfundet ordret i afgørelsen. limit: 1-50."""
    return queries.soeg_retsspoergsmaal(
        tekst, bestemmelse, type, fra_dato, til_dato, udfald, vaegt, kun_verificerede, limit,
        emne, lovomraade, myndighed, klagertype,
    )


@_tool
def om_datagrundlag() -> dict[str, Any]:
    """Hvad databasen indeholder og hvor ny den er: periode og nyeste afgørelse, antal afgørelser med analyse og tekst,
    antal praksislinjer pr. styrke og kontrolstatus, principielle afgørelser, og hvornår praksistolkning og semantisk
    søgning sidst blev opdateret. Brug når brugeren spørger om aktualitet, eller før du udtaler dig om gældende praksis."""
    return queries.om_datagrundlag()


def _saet_nyeste_dato() -> None:
    """Skriv den nyeste afgørelses dato ind i serverens instruktioner (bedste forsøg: kører Neo4j ikke, står der 'i dag')."""
    try:
        nyeste = queries.om_datagrundlag().get("nyeste_afgoerelse")
    except Exception:  # pragma: no cover - databasen kan være nede ved opstart
        nyeste = None
    if not nyeste:
        return
    tekst = _instruktioner(nyeste)
    for navn in ("_lowlevel_server", "_mcp_server"):
        server = getattr(mcp, navn, None)
        if server is not None and hasattr(server, "instructions"):
            server.instructions = tekst


def main() -> None:
    """Start serveren på stdio."""
    s = db.settings()
    log.warning("Starter mfkn-praksis (Neo4j: %s, database: %s)", s["uri"], s["database"])
    _saet_nyeste_dato()
    mcp.run(transport="stdio")


if __name__ == "__main__":  # pragma: no cover
    main()
