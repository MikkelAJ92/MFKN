"""Rå API-objekt → Extraction (datakontrakten i models.py).

Kobler parseren og alle extractors sammen:

    ext = extract_one(raw_dict)
    stats = extract_all()          # data/raw/*.json → data/extracted/*.json
"""
from __future__ import annotations

import json
import logging
import os
import time
from collections.abc import Iterator
from pathlib import Path

from . import config
from .extract.areas import extract_kommuner, extract_omraader
from .extract.authority import extract_paaklagede
from .extract.laws import extract_laws
from .extract.outcome import extract_afgjort_af, extract_klagegebyr, extract_udfald
from .extract.refs import extract_refs
from .extract.topics import extract_emner
from .extract.vocab import normalize_udsteder
from .models import AfgoerelseInfo, Extraction, Lovomraade
from .parse import clean, parse_body

log = logging.getLogger(__name__)

# Alle portalens lovområder (fra /api/sitesettings), så afgørelser med flere
# lovområder også får de "fremmede" lovområder med rigtigt id.
ALLE_LOVOMRAADER: dict[str, str] = {
    "Aktindsigt": "bf0f26f7-3afe-459d-a4af-2f55a21efce7",
    "Arealstøtte": "acd08b28-e7bd-4fdb-bd53-2e398c6c206a",
    "Dyresundhed og –velfærd": "c7c7cde2-9a5c-4856-be80-efedbe82d920",
    "Dyrlægelov": "c82028b9-34f4-47c2-bb77-eb49480530ff",
    "Fiskeri": "662382ec-10c0-4c12-a732-90e263121e47",
    "Foder": "236fcd23-83ed-4120-a5d2-5258d0717fdb",
    "Fredning mv.": "1805a1fe-2c50-41bb-9db6-4355c7f7f2c5",
    "Fødevarer": "4a9c3924-1632-4fb0-8d13-fc1b4969027d",
    "Havmiljøloven": "87a6b34d-e6de-4ab9-b787-7884b4ccbd4d",
    "Husdyrbrugloven": "15fb3eac-8420-4c96-8005-168c54234680",
    "Jordforureningsloven": "15439758-bad4-442a-8b00-dfc9a94f62e3",
    "Krydsoverensstemmelse og konditionalitet": "0dd7b583-46dd-4aaa-9b27-04661f4299d5",
    "Kystbeskyttelsesloven": "42f6c073-58ef-44c7-8c1d-3654e7acac3e",
    "Landbrugsloven": "41b34909-1048-43d3-b13b-a8ec3fca34d9",
    "Miljøbeskyttelsesloven": "b87c174f-b78f-4a71-8344-f9049566f3fb",
    "Miljømålsloven og vandplanlægningsloven": "462d19b0-c662-44ab-ae52-5826e3cc7b7b",
    "Miljøvurdering af konkrete projekter": "36c77223-f646-4aee-823a-095f84e979d6",
    "Miljøvurdering af planer og programmer": "8aff4a0d-edca-4ec5-848a-50b5ca224938",
    "Museumsloven": "c2708c5c-b18c-40aa-8217-c4da2625bfc4",
    "NBL - beskyttede naturtyper": "65a6d80e-f89c-4575-9147-4aa8f50344be",
    "NBL - beskyttelseslinier": "615ed5e3-eb89-4502-a0d0-3f5909907972",
    "NBL - fredningsområdet": "d1981265-0e9c-4afc-83bd-aec6503d8d25",
    "NBL - øvrige": "fffc6e80-73f0-48ea-8af2-387bdceb46e6",
    "Planter": "bc755faa-a3ac-4f22-8306-8dc97c24fa94",
    "Projektstøtte": "fe41cdf7-2fce-42d8-a88b-6aaa45a4b9f9",
    "Råstofloven": "29e672b5-9460-48cd-b352-00df5c7e8a1c",
    "Skovloven": "a6c4ef83-6035-4f25-9cfd-206ba3b22943",
    "Vandforsyningsloven": "5082bcee-b3ce-4a75-b615-0b76c7dc4bed",
    "Vandløbsloven": "6fc0d44d-2f3f-4e14-bf25-94059f349509",
    "Økologi": "991b2673-ce43-493c-a929-070f7bb0a78e",
    "Øvrige lovområder": "02af2fab-2fe5-44fd-8d31-c2163a3a897a",
}


def _lovomraader(raw: dict) -> list[Lovomraade]:
    out: dict[str, Lovomraade] = {}
    for navn in raw.get("categories") or []:
        lid = ALLE_LOVOMRAADER.get(navn) or "navn:" + navn.lower()
        out[lid] = Lovomraade(id=lid, navn=navn)
    for lid in raw.get("_lovomraade_ids") or []:
        if lid not in out and lid in config.LOVOMRAADER:
            out[lid] = Lovomraade(id=lid, navn=config.LOVOMRAADER[lid])
    return list(out.values())


def extract_one(raw: dict) -> Extraction:
    doc = parse_body(raw.get("body"))
    titel = clean(raw.get("title") or "")
    jnr = [j for j in (raw.get("jnr") or []) if j]

    udsteder = raw.get("authority")
    info = AfgoerelseInfo(
        id=raw["id"],
        titel=titel,
        dato=(raw.get("date") or None) and str(raw["date"])[:10],
        publiceret=raw.get("published_date"),
        jnr=jnr,
        url=config.RULING_URL.format(id=raw["id"]),
        udsteder=udsteder,
        lovomraader=_lovomraader(raw),
        resume=clean(parse_body(raw.get("abstract")).tekst) if raw.get("abstract") else "",
        tekst=doc.tekst,
        er_naevnsafgoerelse=raw.get("is_board_ruling"),
        indbragt_for_domstol=raw.get("is_brought_to_court"),
        er_principafgoerelse=raw.get("is_principle_ruling"),
        klagegebyr_tilbagebetales=extract_klagegebyr(doc),
        afgjort_af=extract_afgjort_af(doc),
        udsteder_kode=normalize_udsteder(udsteder),
        har_bilag=bool(raw.get("documents") or raw.get("attachments")),
    )
    hjemmel, bestemmelser, retsakter, udgaver = extract_laws(doc)
    domme, afgrefs = extract_refs(doc, jnr)
    paaklagede = extract_paaklagede(doc, titel)
    return Extraction(
        afgoerelse=info,
        hjemmel=hjemmel,
        bestemmelser=bestemmelser,
        retsakter=retsakter,
        udgaver=udgaver,
        paaklagede=paaklagede,
        udfald=extract_udfald(doc, titel),
        emner=extract_emner(doc, titel),
        domme=domme,
        afgoerelsesreferencer=afgrefs,
        omraader=extract_omraader(doc),
        kommuner=extract_kommuner(doc, titel, paaklagede),
    )


def iter_raw(raw_dir: Path = config.RAW_DIR) -> Iterator[dict]:
    for p in sorted(Path(raw_dir).glob("*.json")):
        yield json.loads(p.read_text(encoding="utf-8"))


def extract_all(raw_dir: Path = config.RAW_DIR, out_dir: Path = config.EXTRACTED_DIR) -> dict:
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    t0 = time.time()
    n = fejl = 0
    for raw in iter_raw(raw_dir):
        try:
            ext = extract_one(raw)
        except Exception:  # én defekt afgørelse må ikke stoppe hele kørslen
            log.exception("Udtræk fejlede for %s", raw.get("id"))
            fejl += 1
            continue
        tmp = out_dir / f"{ext.afgoerelse.id}.json.tmp"
        tmp.write_text(json.dumps(ext.to_dict(), ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, out_dir / f"{ext.afgoerelse.id}.json")
        n += 1
        if n % 500 == 0:
            log.info("Udtrukket %d afgørelser …", n)
    stats = {"udtrukket": n, "fejl": fejl, "sekunder": round(time.time() - t0, 1)}
    log.info("Udtræk færdigt: %s", stats)
    return stats
