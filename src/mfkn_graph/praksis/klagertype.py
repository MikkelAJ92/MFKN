"""Målrettet udfyldning af `klagertyper` på eksisterende analyser hvor værdien er `ukendt`.

Kører i to trin:
  Pas A (gratis, deterministisk regex): høj-præcisions mønstre over indledningen af `klagen`-sektionen
    (fx "påklaget ... af Danmarks Naturfredningsforening", "af en omboende", "af en grundejerforening",
    "af Fredericia Kommune"). Tvetydige klagere som "ejendommens ejer" eller "vandværket" springes bevidst over i pas A.
  Pas B (valgfri Haiku-batch, `--med-llm --yes`): klassificerer resterende `ukendt`-sager ud fra titel, indledning
    og første 2.000 tegn af `klagen`. Følger samme estimat-før-kørsel-princip som `analyse` og `praksislinjer`.
"""
from __future__ import annotations

import logging
import re
import time
from typing import Any, Callable

from pydantic import ValidationError

from ..tools import db
from . import inputs, llm, prompts, run
from .schema import KlagertypeSvar, output_format

log = logging.getLogger(__name__)

DEFAULT_KLAGERTYPE_MODEL = "claude-haiku-5-5"
KLAGERTYPE_MAX_TOKENS = 256
OUTPUT_TOKENS_PR_KLAGERTYPE = 80
EFFORT_KLAGERTYPE = "low"
KLAGERTYPE_VERSION = "klagertype-v1"

_REKKEFOELGE = ("nabo", "forening", "virksomhed", "ansoeger", "myndighed", "borger")

SYSTEM_KLAGERTYPE = """\
Du klassificerer hvem der har klaget til Miljø- og Fødevareklagenævnet (eller dets forgængere) i en konkret sag. \
Du får afgørelsens titel, indledning og starten af klageafsnittet.

Tilladte værdier i `klagertyper` (en eller flere hvis flere klagertyper klager sammen):
- nabo: nabo, omboende, genbo eller ejere af nærliggende ejendomme/matrikler, der klager over påvirkning.
- forening: foreninger, organisationer, forbund, borgergrupper, grundejerforeninger, lokalforeninger, \
Danmarks Naturfredningsforening, DOF, Sportsfiskerforbundet m.v. (også anonymiseret som [Forening1]).
- virksomhed: erhvervsvirksomhed, landbrug, vandværk, forsyningsselskab, havn, A/S, ApS m.v., når virksomheden klager \
(fx som berørt virksomhed eller som adressat for et påbud/forbud).
- ansoeger: ansøger eller bygherre, der klager over afslag, vilkår eller krav vedrørende sin egen ansøgning/projekt \
(inkl. ejendommens ejer, når denne har søgt om tilladelse/dispensation/godkendelse).
- myndighed: kommune, styrelse, region eller anden offentlig myndighed, der SELV klager. \
Medtag ALDRIG den påklagede myndighed (den kommune/styrelse hvis afgørelse er påklaget).
- borger: privatperson, beboer eller ejendommens ejer i en ikke-erhvervsmæssig sag uden ansøgning (fx påbud/forbud/plan).
- ukendt: kun hvis det ikke kan aflæses af teksten hvem der klager. Brug aldrig `ukendt` sammen med andre typer."""

# --------------------------------------------------------------------------- Pas A: høj-præcisions regex

# Sætningsslut der undgår forkortelser (ca., nr., jf., d., kl., m.fl., m.v., stk.) og ordenstal (24.)
_SAETNING_SLUT = re.compile(r"(?<!\bca)(?<!\bnr)(?<!\bjf)(?<!\bd)(?<!\bkl)(?<!\bm\.fl)(?<!\bm\.v)(?<!\bstk)(?<!\d)\.(?:\s|$)")

_PAAKLAGET_AF = re.compile(
    r"\b(?:påklaget|indgivet|fremsendt)\s+(?:til\s+[^.\n]{0,120}?\s+)?af\s+", re.I)
_AF_PAAKLAGET = re.compile(
    r"\ber\s+den\s+\d{1,2}\.\s+[a-zæøå]+(?:\s+\d{4})?\s+(af\s+[^.\n]{3,260}?)\s+påklaget\s+til\b", re.I)
_KLAGEDE = re.compile(
    r"^\s*([A-ZÆØÅ][^.\n]{2,160}?)\s+(?:på)?klagede\s+(?:med\b|ved\b|rettidig\w*\b|den\b|over\b)", re.M)

_STRIP_REPR = re.compile(r",?\s*(?:der|som|hvoraf\s+[^,.;]+)\s+er\s+repræsenteret\s+(?:ved|af)\s+[^,.;()]+", re.I)
_STRIP_STED_KOMMUNE = re.compile(
    r"\b(?:i|ved|til|fra|over|for|hos|af\s+\w+\s+i)\s+[A-ZÆØÅ][a-zæøåA-ZÆØÅ-]*(?:\s+[A-ZÆØÅ][a-zæøåA-ZÆØÅ-]*)?\s+Kommune\b")

_KENDTE_NGO_START = re.compile(
    r"^\s*(?:Danmarks\s+Naturfredningsforening|Dansk\s+Ornitologisk\s+Forening|Danmarks\s+Sportsfiskerforbund|"
    r"Danmarks\s+Fiskeriforening|Friluftsrådet|Dansk\s+Botanisk\s+Forening|NOAH|Greenpeace)\b", re.I)

# Tvetydige klagere der i praksis fordeler sig på ansoeger/borger/virksomhed — overlades til pas B (LLM)
_TVETYDIG_KLAGER = re.compile(
    r"\b(?:ejendommens\s+ejer\w*|ejer(?:en|ne)?\s+af|lodsejer\w*|bredejer\w*|sommerhusejer\w*|medejer\w*|"
    r"adressat(?:en|er)?|vandværk(?:et|er)?)\b|\[(?:V|Virksomhed|Ejer|Klager)\d*\]", re.I)

_M_NABO = re.compile(r"\b(?:omboende|nabo(?:er|erne|en)?|genbo(?:er|erne|en)?)\b", re.I)
_M_FORENING = re.compile(
    r"\b(?:Danmarks\s+Naturfredningsforening|Dansk\s+Ornitologisk\s+Forening|Danmarks\s+Sportsfiskerforbund|"
    r"Danmarks\s+Fiskeriforening|Friluftsrådet|Dansk\s+Botanisk\s+Forening|NOAH|Greenpeace|"
    r"grundejerforening\w*|beboerforening\w*|lokalforening\w*|borgerforening\w*|fiskeriforening\w*|"
    r"forening(?:en|er|erne)?|forbund(?:et)?|borgergruppe(?:n|r)?|producent\s*organisation\w*|"
    r"sammenslutning(?:en)?|laug(?:et)?)\b|\[Forening\s*\d*\]", re.I)
_M_ANSOEGER = re.compile(r"\b(?:ansøger(?:en|ne)?|bygherre(?:n|ne)?)\b", re.I)
_M_VIRKSOMHED = re.compile(
    r"(?<!\btil\s)(?<!\bved\s)(?<!\bfra\s)(?<!\bmod\s)(?<!\bover\s)(?<!\bom\s)"
    r"\b(?:(?:en\s+(?:omkringliggende|nærliggende|lokal)\s+)?virksomhed(?:en|er)?|"
    r"\w+virksomhed(?:en|er)?|A/S|ApS|I/S|P/S|K/S)\b", re.I)
_M_MYNDIGHED = re.compile(
    r"(?:(?<!\bi\s)(?<!\bved\s)(?<!\btil\s)(?<!\bfra\s)(?<!\bover\s)(?<!\bfor\s)(?<!\bhos\s)"
    r"\b[A-ZÆØÅ][a-zæøåA-ZÆØÅ-]+(?:\s+[A-ZÆØÅ][a-zæøåA-ZÆØÅ-]+)?\s+Kommune\b|"
    r"\b(?:Miljøstyrelsen|Naturstyrelsen|Kystdirektoratet|Vejdirektoratet|Trafikstyrelsen|"
    r"Energistyrelsen|Søfartsstyrelsen|Fiskeristyrelsen|Landbrugsstyrelsen|Slots-\s*og\s+Kulturstyrelsen|"
    r"Banedanmark|Region\s+(?:Hovedstaden|Sjælland|Syddanmark|Midtjylland|Nordjylland))\b)")
_M_BORGER = re.compile(
    r"\b(?:en\s+borger|flere\s+borgere|en\s+gruppe\s+(?:af\s+)?borgere|privatperson(?:er)?|"
    r"en\s+beboer|flere\s+beboere|beboere\s+i)\b", re.I)


def _foerste_saetning(tekst: str, start: int = 0) -> str:
    sub = tekst[start:start + 500]
    m = _SAETNING_SLUT.search(sub)
    return sub[:m.start()].strip() if m else sub.split("\n", 1)[0].strip()


def _udtraek_klager_frase(klagen_tekst: str) -> str:
    """Udtræk den del af klage-indledningen, der navngiver hvem der klager (uden den påklagede myndighed)."""
    head = (klagen_tekst or "").strip()[:900]
    if not head:
        return ""
    m = _PAAKLAGET_AF.search(head)
    if m:
        return _foerste_saetning(head, m.end())
    m = _AF_PAAKLAGET.search(head)
    if m:
        return m.group(1).strip()
    m = _KLAGEDE.search(head)
    if m:
        return m.group(1).strip()
    m = _KENDTE_NGO_START.match(head)
    if m:
        return m.group(0).strip()
    return ""


def gaet_klagertyper_regex(klagen_tekst: str, indledning: str = "") -> list[str]:
    """Høj-præcisions gæt på `klagertyper` ud fra `klagen`-sektionen. Returnerer `[]` ved tvivl/tvetydighed."""
    frase = _udtraek_klager_frase(klagen_tekst)
    if not frase and indledning:
        # Sjælden fallback hvis klage-sætningen ligger i indledningen
        frase = _udtraek_klager_frase(indledning)
    if not frase:
        return []
    ren = _STRIP_STED_KOMMUNE.sub("", _STRIP_REPR.sub("", frase))
    if _TVETYDIG_KLAGER.search(ren):
        return []
    fund: set[str] = set()
    if _M_NABO.search(ren):
        fund.add("nabo")
    if _M_FORENING.search(ren):
        fund.add("forening")
    if _M_ANSOEGER.search(ren):
        fund.add("ansoeger")
    if _M_VIRKSOMHED.search(ren):
        fund.add("virksomhed")
    if _M_MYNDIGHED.search(ren):
        fund.add("myndighed")
    if _M_BORGER.search(ren):
        fund.add("borger")
    return [k for k in _REKKEFOELGE if k in fund]


# --------------------------------------------------------------------------- DB-opslag til klagen-tekst

_KLAGE_META = """
MATCH (a:Afgoerelse) WHERE a.id IN $ids
RETURN a.id AS id, a.titel AS titel, a.tekst AS tekst
"""
_KLAGE_CHUNKS = """
MATCH (t:Tekstafsnit) WHERE t.afgoerelse_id IN $ids AND t.sektionstype IN $typer
RETURN t.afgoerelse_id AS afg, t.nr AS nr, t.overskrift AS overskrift, t.sektionstype AS sektionstype, t.tekst AS tekst
ORDER BY t.afgoerelse_id, t.nr
"""


def hent_klagetekster(ids: list[str], chunk_size: int = 200) -> dict[str, dict[str, str]]:
    """Hent titel, indledning og klagen-sektion (eller fallback-tekst) fra Neo4j for en liste afgørelses-id'er."""
    res: dict[str, dict[str, str]] = {}
    for i in range(0, len(ids), chunk_size):
        part = ids[i:i + chunk_size]
        metas = {r["id"]: r for r in db.read(_KLAGE_META, ids=part)}
        by: dict[str, list[dict[str, Any]]] = {}
        for r in db.read(_KLAGE_CHUNKS, ids=part, typer=[inputs.INDLEDNING, inputs.KLAGEN]):
            by.setdefault(r["afg"], []).append(r)
        for id_ in part:
            m = metas.get(id_)
            if not m:
                continue
            ch = by.get(id_, [])
            intro = "\n\n".join(s["tekst"] for s in inputs.saml_chunks([c for c in ch if c["sektionstype"] == inputs.INDLEDNING]))
            kl = "\n\n".join(s["tekst"] for s in inputs.saml_chunks([c for c in ch if c["sektionstype"] == inputs.KLAGEN]))
            res[id_] = {"titel": m.get("titel") or "", "indledning": intro, "klagen": kl,
                        "tekst": (m.get("tekst") or "").strip()}
    return res


# --------------------------------------------------------------------------- Pas B: Haiku LLM

def _er_ukendt(rec: dict[str, Any]) -> bool:
    kt = (rec.get("analyse") or {}).get("klagertyper") or []
    return not kt or kt == ["ukendt"]


def _bygg_bruger_klagertype(t: dict[str, str]) -> str:
    parts = [f"<titel>\n{t.get('titel') or '—'}\n</titel>"]
    intro = (t.get("indledning") or "").strip()
    kl = (t.get("klagen") or "").strip()
    if intro:
        parts.append("<indledning>\n" + inputs._afkort(intro, 1000) + "\n</indledning>")
    if kl:
        parts.append("<klagen>\n" + inputs._afkort(kl, 2000) + "\n</klagen>")
    elif not intro and t.get("tekst"):
        parts.append("<tekst>\n" + inputs._afkort(t["tekst"], 2500) + "\n</tekst>")
    parts.append("Angiv klagertyper for denne afgørelse.")
    return "\n\n".join(parts)


def _normaliser_klagertyper(kt: list[str]) -> list[str]:
    clean = [k for k in dict.fromkeys(kt) if k in _REKKEFOELGE]
    return [k for k in _REKKEFOELGE if k in clean] or ["ukendt"]


def _opdater_analyse_fil(afg_id: str, klagertyper: list[str], kilde: str) -> bool:
    """Opdater `analyse.klagertyper` atomisk i data/llm/analyse/{afg_id}.json."""
    f = run.analyse_fil(afg_id)
    rec = llm.laes_json(f)
    if not rec or rec.get("status") != "ok" or not isinstance(rec.get("analyse"), dict):
        return False
    rec["analyse"]["klagertyper"] = klagertyper
    rec["klagertype_kilde"] = kilde
    llm.skriv_json(f, rec)
    return True


def _behandl_llm_svar(afg_id: str, svar: llm.Svar, model: str, dry_run: bool) -> tuple[bool, list[str] | None, str | None]:
    if not svar.ok:
        return False, None, f"{svar.fejltype}: {svar.detalje}"
    try:
        parsed = KlagertypeSvar.model_validate_json(svar.tekst or "")
    except ValidationError as e:
        return False, None, f"skema: {str(e)[:200]}"
    kt = _normaliser_klagertyper(list(parsed.klagertyper))
    if kt == ["ukendt"]:
        return True, kt, None
    if not dry_run:
        _opdater_analyse_fil(afg_id, kt, f"llm:{model}")
    return True, kt, None


def udfyld_klagertyper(
    *,
    ids: list[str] | None = None,
    med_llm: bool = False,
    model: str | None = None,
    mode: str = "batch",
    yes: bool = False,
    resume: str | None = None,
    lokalt: bool | None = None,
    dry_run: bool = False,
    client=None,
    tekst_kilde: Callable[[list[str]], dict[str, dict[str, str]]] | None = None,
    sleep: Callable[[float], None] = time.sleep,
    maks_ventetid: float | None = None,
    out: Callable[[str], None] = print,
) -> dict[str, Any]:
    """Udfyld `klagertyper` på gemte analyser med `ukendt`: først gratis regex (pas A), derefter evt. Haiku (pas B)."""
    model = model or DEFAULT_KLAGERTYPE_MODEL
    if med_llm or resume:
        llm.pris_for(model)

    if resume:
        rec = llm.hent_batch_rec(resume)
        if not rec:
            raise ValueError(f"Batch {resume} findes ikke i {llm.batches_fil()}")
        client = client or llm.make_client()
        out(f"Genoptager klagertype-batch {resume} ({len(rec['custom_ids'])} afgørelser, model {rec['model']})")
        llm.vent_paa_batch(client, resume, sleep=sleep, maks_ventetid=maks_ventetid, out=out)
        return _saml_llm(client, [resume], rec["model"], dry_run, out)

    analyser = run.laes_analyser(kun_ok=True)
    if ids is not None:
        valgt_set = set(ids)
        analyser = {k: v for k, v in analyser.items() if k in valgt_set}
    ukendte = sorted(k for k, v in analyser.items() if _er_ukendt(v))
    out(f"{len(analyser)} gyldige analyser, heraf {len(ukendte)} med klagertype 'ukendt'.")
    if not ukendte:
        return {"ukendt_foer": 0, "regex_loest": 0, "llm_loest": 0, "stadig_ukendt": 0, "fejl": {}}

    hent = tekst_kilde or hent_klagetekster
    tekster = hent(ukendte)

    # Pas A: gratis høj-præcisions regex
    regex_loest: dict[str, list[str]] = {}
    rest: list[str] = []
    mangler_tekst = 0
    for aid in ukendte:
        t = tekster.get(aid)
        if not t:
            mangler_tekst += 1
            continue
        kt = gaet_klagertyper_regex(t.get("klagen") or "", t.get("indledning") or "")
        if kt:
            regex_loest[aid] = kt
            if not dry_run:
                _opdater_analyse_fil(aid, kt, "regex")
        else:
            rest.append(aid)

    out(f"Pas A (regex): {len(regex_loest)} løst gratis, {len(rest)} tilbage"
        + (f", {mangler_tekst} manglede tekst i grafen" if mangler_tekst else "")
        + (" (dry-run: ingen filer ændret)." if dry_run else "."))

    res: dict[str, Any] = {
        "ukendt_foer": len(ukendte),
        "regex_loest": len(regex_loest),
        "mangler_tekst": mangler_tekst,
        "llm_loest": 0,
        "stadig_ukendt": len(rest) + mangler_tekst,
        "fejl": {},
    }
    if not med_llm or not rest:
        return res

    # Pas B: Haiku LLM for de resterende tvetydige/uformaterede sager
    sys_ = prompts.system_blokke(SYSTEM_KLAGERTYPE)
    fmt = output_format(KlagertypeSvar)
    reqs = {aid: llm.byg_request(model, sys_, _bygg_bruger_klagertype(tekster[aid]), fmt,
                                 EFFORT_KLAGERTYPE, KLAGERTYPE_MAX_TOKENS) for aid in rest}
    batch = mode == "batch"
    est_client = client
    if est_client is None and lokalt is not True and llm.har_api_adgang():
        est_client = llm.make_client()
    est = llm.estimer("klagertyper (pas B)", model, list(reqs.values()), OUTPUT_TOKENS_PR_KLAGERTYPE, batch,
                      client=est_client, lokalt=lokalt)
    out(est.tekst())
    if not yes:
        out("Pas B ikke kørt. Tilføj --yes for at køre LLM på de resterende sager.")
        res["estimat"] = est.dict()
        res["afventer_bekraeftelse"] = True
        return res

    client = client or est_client or llm.make_client()
    if not batch:
        import anthropic

        loest = forblev = 0
        fejl: dict[str, str] = {}
        for n, (aid, p) in enumerate(reqs.items(), 1):
            try:
                svar = llm.laes_besked(llm.kald_direkte(client, p))
            except anthropic.APIError as e:
                svar = llm.Svar(False, "api_fejl", f"{type(e).__name__}: {str(e)[:300]}")
            ok, kt, err = _behandl_llm_svar(aid, svar, model, dry_run)
            if not ok:
                fejl[aid] = err or "ukendt fejl"
            elif kt and kt != ["ukendt"]:
                loest += 1
            else:
                forblev += 1
            out(f"  [{n}/{len(reqs)}] {aid}: {kt if ok else err}")
        res["llm_loest"] = loest
        res["stadig_ukendt"] = forblev + len(fejl) + mangler_tekst
        res["fejl"] = fejl
        return res

    bids = llm.opret_batches(client, reqs, trin="klagertyper", model=model, prompt_version=KLAGERTYPE_VERSION)
    out(f"Batches oprettet: {', '.join(bids)} (genoptag med --resume <id>)")
    for b in bids:
        llm.vent_paa_batch(client, b, sleep=sleep, maks_ventetid=maks_ventetid, out=out)
    b_res = _saml_llm(client, bids, model, dry_run, out)
    res["llm_loest"] = b_res["llm_loest"]
    res["stadig_ukendt"] = b_res["stadig_ukendt"] + mangler_tekst
    res["fejl"] = b_res["fejl"]
    return res


def _saml_llm(client, batch_ids: list[str], model: str, dry_run: bool, out) -> dict[str, Any]:
    loest = forblev = 0
    fejl: dict[str, str] = {}
    for b in batch_ids:
        for cid, svar in llm.hent_resultater(client, b).items():
            ok, kt, err = _behandl_llm_svar(cid, svar, model, dry_run)
            if not ok:
                fejl[cid] = err or "ukendt fejl"
            elif kt and kt != ["ukendt"]:
                loest += 1
            else:
                forblev += 1
        llm.gem_batch(b, behandlet=True)
    out(f"Pas B færdig: {loest} løst, {forblev} fortsat ukendt, {len(fejl)} fejl.")
    return {"llm_loest": loest, "stadig_ukendt": forblev + len(fejl), "fejl": fejl}
