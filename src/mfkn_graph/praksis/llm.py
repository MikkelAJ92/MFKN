"""Fælles LLM-maskineri: klient, prisberegning/estimat, Message Batches (opret, poll, hent) og fil-lager.

Alt der kalder API'et tager en injicérbar `client` (tests bruger en fake). Intet i dette modul kalder API'et uden at
få en klient — `make_client()` bygges først når en kørsel er bekræftet.
"""
from __future__ import annotations

import json
import logging
import os
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from .. import config

log = logging.getLogger(__name__)


# --------------------------------------------------------------------------- klient

def har_api_adgang() -> bool:
    """Heuristik: er der noget der ligner API-adgang? (Bruges kun til at vælge lokalt estimat uden netværkskald.)"""
    if any(os.environ.get(k) for k in ("MFKN_ANTHROPIC_API_KEY", "ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN")):
        return True
    cfg = os.environ.get("ANTHROPIC_CONFIG_DIR")
    cand = [Path(cfg)] if cfg else []
    cand += [Path.home() / ".config" / "anthropic", Path.home() / ".anthropic"]
    return any(p.exists() for p in cand)


def make_client():
    """`anthropic.Anthropic` med eksplicit base_url (aldrig et fremmed ANTHROPIC_BASE_URL fra miljøet).

    Nøgle: `MFKN_ANTHROPIC_API_KEY` hvis sat; ellers SDK'ens standard (ANTHROPIC_API_KEY / `ant auth login`-profil)."""
    import anthropic

    kw: dict[str, Any] = {"base_url": config.ANTHROPIC_BASE_URL}
    key = os.environ.get("MFKN_ANTHROPIC_API_KEY")
    if key:
        kw["api_key"] = key
    return anthropic.Anthropic(**kw)


# --------------------------------------------------------------------------- priser og estimat

def pris_for(model: str) -> tuple[float, float]:
    if model in config.LLM_PRISER:
        return config.LLM_PRISER[model]
    # Datostemplede snapshots, fx 'claude-opus-5-5-20260601'
    for kendt, pris in config.LLM_PRISER.items():
        if model.startswith(kendt + "-"):
            return pris
    # Kendt Claude-familie (fx 'claude-opus-4-6' eller 'claude-sonnet-4-5') -> brug familiens referencepris med advarsel
    low = model.lower()
    if low.startswith("claude-"):
        for fam in ("opus", "sonnet", "haiku"):
            if f"-{fam}" in low:
                for kendt, pris in config.LLM_PRISER.items():
                    if fam in kendt:
                        log.warning("Model '%s' er ikke eksplicit i config.LLM_PRISER; bruger prisen for '%s' til estimat.", model, kendt)
                        return pris
    raise ValueError(f"Ukendt model '{model}' i prisgrundlaget. Kendte: {', '.join(config.LLM_PRISER)} "
                     "(tilføj til config.LLM_PRISER).")


def omkostning(model: str, input_tokens: float, output_tokens: float, batch: bool) -> dict[str, float]:
    pin, pout = pris_for(model)
    f = config.BATCH_RABAT if batch else 1.0
    i, o = input_tokens * pin / 1e6 * f, output_tokens * pout / 1e6 * f
    return {"input_usd": round(i, 2), "output_usd": round(o, 2), "total_usd": round(i + o, 2)}


@dataclass
class Estimat:
    trin: str
    model: str
    antal: int
    input_tokens: int
    output_tokens: int
    batch: bool
    metode: str  # 'count_tokens' | 'lokalt (tegn/3,3)'
    input_usd: float
    output_usd: float
    total_usd: float
    noter: str = ""

    def tekst(self) -> str:
        return (f"Estimat {self.trin} · {self.model} · {'batch (−50 %)' if self.batch else 'direkte'}: "
                f"{self.antal} kald, ca. {self.input_tokens / 1e6:.2f} mio. input-tokens + "
                f"{self.output_tokens / 1e6:.2f} mio. output-tokens ({self.metode}) → "
                f"ca. ${self.total_usd:,.2f} (input ${self.input_usd:,.2f}, output ${self.output_usd:,.2f})"
                + (f". {self.noter}" if self.noter else ""))

    def dict(self) -> dict[str, Any]:
        return self.__dict__.copy()


def estimer(trin: str, model: str, requests: list[dict[str, Any]], output_pr_kald: int, batch: bool,
            client=None, lokalt: bool | None = None, sample: int = 8) -> Estimat:
    """Estimér omkostning for en liste request-parametre (system + messages + output_config).

    Med `client` (og lokalt != True): `count_tokens` på et jævnt fordelt udsnit (≤ sample) skaleres op efter tegn.
    Ellers (eller hvis kaldet fejler): tegn / config.CHARS_PER_TOKEN."""
    def chars(p: dict[str, Any]) -> int:
        sys_ = p.get("system")
        s = sys_ if isinstance(sys_ , str) else "".join(b.get("text", "") for b in (sys_ or []))
        return len(s) + sum(len(m["content"]) if isinstance(m["content"], str) else 0 for m in p["messages"])

    sizes = [chars(p) for p in requests]
    total_chars = sum(sizes)
    metode, noter = "lokalt (tegn/3,3)", ""
    inp = total_chars / config.CHARS_PER_TOKEN
    if requests and client is not None and lokalt is not True:
        order = sorted(range(len(requests)), key=lambda i: sizes[i])
        n = min(sample, len(order))
        pick = [order[round(j * (len(order) - 1) / max(n - 1, 1))] for j in range(n)]
        try:
            tok = 0
            ch = 0
            for i in dict.fromkeys(pick):
                p = requests[i]
                kw: dict[str, Any] = {"model": model, "messages": p["messages"], "system": p.get("system")}
                fmt = (p.get("output_config") or {}).get("format")
                if fmt:
                    kw["output_config"] = {"format": fmt}
                r = client.messages.count_tokens(**kw)
                tok += r.input_tokens
                ch += sizes[i]
            inp = tok / ch * total_chars
            metode = f"count_tokens på {len(set(pick))} stk. skaleret"
        except Exception as e:  # noqa: BLE001 - fald tilbage til lokalt skøn
            noter = f"count_tokens fejlede ({type(e).__name__}: {str(e)[:120]}); lokalt skøn brugt."
            log.warning(noter)
    elif client is None or lokalt is True:
        noter = "Lokalt skøn uden API-kald (usikkert; kør uden --lokalt-estimat med API-adgang for count_tokens)."
    out = output_pr_kald * len(requests)
    c = omkostning(model, inp, out, batch)
    return Estimat(trin, model, len(requests), int(inp), int(out), batch, metode, c["input_usd"], c["output_usd"],
                   c["total_usd"], noter)


# --------------------------------------------------------------------------- filer

def llm_dir(*dele: str) -> Path:
    p = Path(config.LLM_DIR).joinpath(*dele)
    return p


def skriv_json(path: Path, obj: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    tmp.replace(path)


def laes_json(path: Path, default: Any = None) -> Any:
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        return default


def batches_fil() -> Path:
    return llm_dir("batches.json")


def gem_batch(batch_id: str, **felter: Any) -> dict[str, Any]:
    data = laes_json(batches_fil(), {}) or {}
    rec = data.setdefault(batch_id, {})
    rec.update(felter)
    skriv_json(batches_fil(), data)
    return rec


def hent_batch_rec(batch_id: str) -> dict[str, Any] | None:
    return (laes_json(batches_fil(), {}) or {}).get(batch_id)


# --------------------------------------------------------------------------- requests, svar

def byg_request(model: str, system: list[dict[str, Any]], bruger: str, schema_format: dict[str, Any], effort: str,
                max_tokens: int) -> dict[str, Any]:
    """Parametre til messages.create / batch. Intet `thinking`-felt (kan ikke slås fra på Opus 5.5), ingen prefill,
    ingen forced tool_choice; struktureret output via output_config.format."""
    return {"model": model, "max_tokens": max_tokens, "system": system,
            "messages": [{"role": "user", "content": bruger}],
            "output_config": {"effort": effort, "format": schema_format}}


def brug(usage: Any) -> dict[str, int]:
    return {k: int(getattr(usage, k, 0) or 0) for k in
            ("input_tokens", "output_tokens", "cache_creation_input_tokens", "cache_read_input_tokens")}


@dataclass
class Svar:
    """Resultat af ét kald, uafhængigt af batch/direkte."""
    ok: bool
    fejltype: str | None = None  # refusal | max_tokens | skema | api_fejl | afsluttet_uden_svar | ...
    detalje: str | None = None
    tekst: str | None = None
    stop_reason: str | None = None
    usage: dict[str, int] | None = None


def laes_besked(message: Any) -> Svar:
    """Tjek stop_reason FØR indholdet læses."""
    sr = getattr(message, "stop_reason", None)
    u = brug(getattr(message, "usage", None))
    if sr == "refusal":
        sd = getattr(message, "stop_details", None)
        kat = getattr(sd, "category", None) if sd else None
        return Svar(False, "refusal", f"kategori: {kat}" if kat else None, None, sr, u)
    if sr == "max_tokens":
        return Svar(False, "max_tokens", "svaret blev afkortet; hæv max_tokens", None, sr, u)
    if sr not in ("end_turn", "stop_sequence", None):
        return Svar(False, "uventet_stop_reason", str(sr), None, sr, u)
    tekst = "".join(getattr(b, "text", "") for b in (getattr(message, "content", None) or [])
                    if getattr(b, "type", None) == "text")
    if not tekst.strip():
        return Svar(False, "tomt_svar", "ingen tekstblok i svaret", None, sr, u)
    return Svar(True, None, None, tekst, sr, u)


def kald_direkte(client, params: dict[str, Any]) -> Any:
    """Ét kald; streaming ved store max_tokens (undgår SDK'ens/serverens timeout for lange non-streaming kald)."""
    if params["max_tokens"] > 16000:
        with client.messages.stream(**params) as s:
            return s.get_final_message()
    return client.messages.create(**params)


# --------------------------------------------------------------------------- batches

def opret_batches(client, requests: dict[str, dict[str, Any]], *, trin: str, model: str, prompt_version: str,
                  ekstra: dict[str, Any] | None = None) -> list[str]:
    """Opret batches (≤ BATCH_MAX_REQUESTS pr. batch) og gem dem i batches.json. Returnerer batch-id'er."""
    ids = list(requests)
    out = []
    for i in range(0, len(ids), config.BATCH_MAX_REQUESTS):
        part = ids[i:i + config.BATCH_MAX_REQUESTS]
        b = client.messages.batches.create(requests=[{"custom_id": cid, "params": requests[cid]} for cid in part])
        gem_batch(b.id, trin=trin, model=model, prompt_version=prompt_version, custom_ids=part,
                  oprettet=time.strftime("%Y-%m-%dT%H:%M:%S"), status="in_progress", behandlet=False,
                  **(ekstra or {}))
        log.info("batch %s oprettet med %d requests", b.id, len(part))
        out.append(b.id)
    return out


def vent_paa_batch(client, batch_id: str, *, sleep: Callable[[float], None] = time.sleep, start: float = 30.0,
                   faktor: float = 1.5, maks: float = 300.0, maks_ventetid: float | None = None,
                   out: Callable[[str], None] = print) -> Any:
    """Poll med eksponentiel backoff indtil processing_status == 'ended'."""
    vent, brugt = start, 0.0
    while True:
        b = client.messages.batches.retrieve(batch_id)
        rc = getattr(b, "request_counts", None)
        if b.processing_status == "ended":
            gem_batch(batch_id, status="ended")
            return b
        out(f"  batch {batch_id}: {b.processing_status}"
            + (f" ({getattr(rc, 'processing', '?')} under behandling, {getattr(rc, 'succeeded', '?')} færdige)" if rc else ""))
        if maks_ventetid is not None and brugt >= maks_ventetid:
            raise TimeoutError(f"Batch {batch_id} er ikke færdig efter {brugt:.0f} s. Genoptag med --resume {batch_id}.")
        sleep(vent)
        brugt += vent
        vent = min(vent * faktor, maks)


def hent_resultater(client, batch_id: str) -> dict[str, Svar]:
    """custom_id -> Svar. Rækkefølgen af resultater er vilkårlig; vi nøgler på custom_id."""
    res: dict[str, Svar] = {}
    for r in client.messages.batches.results(batch_id):
        t = r.result.type
        if t == "succeeded":
            res[r.custom_id] = laes_besked(r.result.message)
        elif t == "errored":
            e = getattr(r.result, "error", None)
            inner = getattr(e, "error", e)
            typ = getattr(inner, "type", None) or "ukendt"
            msg = getattr(inner, "message", None)
            res[r.custom_id] = Svar(False, "api_fejl", f"{typ}: {msg}" if msg else typ)
        else:  # canceled | expired
            res[r.custom_id] = Svar(False, t, "kan genkøres")
    return res
