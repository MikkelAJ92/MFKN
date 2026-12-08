"""Nævnets begrundelse i fuld tekst til den statiske viewer (data/t/NN.js).

For hver afgørelse udtages afsnittene med nævnets vurdering/begrundelse og selve afgørelsen (samme
sektionsinddeling som den semantiske søgning, `search.chunking`). Afgørelser uden genkendelige overskrifter
får hele teksten. Hver datafil er én gzip-komprimeret, base64-kodet JSON-ordbog {indeks: [tekst, kun_vurdering]},
som siden pakker ud med DecompressionStream, først når en begrundelse vises eller Claude beder om den.

Teksten bygges fra data/raw (ikke Neo4j), så den ikke afhænger af, at embeddings er bygget.
"""
from __future__ import annotations

import base64
import gzip
import json
import logging
from pathlib import Path

from .. import config
from ..parse import parse_body
from ..search.chunking import _FN_MARK, _sections

log = logging.getLogger(__name__)

MAKS = 60000  # tegn pr. afgørelse; længere tekster afkortes med en note


def tekst(html: str) -> tuple[str, bool]:
    """HTML -> (tekst med '## '-overskrifter, True hvis det er nævnets vurdering og ikke hele teksten)."""
    doc = parse_body(html)
    if not doc.afsnit:
        return "", False
    secs, headed = _sections(doc)
    if headed and not any(s.type == "naevnets_vurdering" for s in secs):
        for s in secs:  # ældre struktur: overskriften "Afgørelse" rummer hele begrundelsen
            if s.path and s.type == "afgoerelse":
                s.type = "naevnets_vurdering"
    valgt = [s for s in secs if s.type == "naevnets_vurdering" or (s.type == "afgoerelse" and s.path)]
    kun_vurdering = bool(valgt)
    dele = []
    for s in valgt or secs:
        paras = [" ".join(_FN_MARK.sub("", p).split()) for p in s.paras]
        paras = [p for p in paras if p]
        if not paras:
            continue
        overskrift = s.path.split(" > ")[-1].strip() if s.path else ""
        dele.append((f"## {overskrift}\n" if overskrift else "") + "\n".join(paras))
    t = "\n\n".join(dele)
    if len(t) > MAKS:
        t = t[:MAKS].rsplit("\n", 1)[0] + "\n\n[Teksten er afkortet her – læs hele afgørelsen på mfkn.naevneneshus.dk]"
    return t, kun_vurdering


def byg(afg: list[tuple[str, int]], raw_dir: Path | str = config.RAW_DIR) -> dict[int, dict[int, list]]:
    """[(afgørelses-id, spand)] i indeksrækkefølge -> {spand: {indeks: [tekst, 0/1]}}."""
    ud: dict[int, dict[int, list]] = {}
    mangler = 0
    for i, (afg_id, sp) in enumerate(afg):
        f = Path(raw_dir) / f"{afg_id}.json"
        try:
            body = json.loads(f.read_text(encoding="utf-8")).get("body") or ""
        except FileNotFoundError:
            body = ""
        t, kun = tekst(body) if body else ("", False)
        if not t:
            mangler += 1
            continue
        ud.setdefault(sp, {})[i] = [t, 1 if kun else 0]
    log.info("begrundelser: %d afgørelser, %d uden tekst", sum(len(v) for v in ud.values()), mangler)
    return ud


def pak(d: dict[int, list]) -> str:
    """{indeks: [tekst, flag]} -> base64(gzip(json))."""
    raw = json.dumps({str(k): v for k, v in sorted(d.items())}, ensure_ascii=False, separators=(",", ":"))
    return base64.b64encode(gzip.compress(raw.encode("utf-8"), compresslevel=9, mtime=0)).decode("ascii")


def pak_ud(s: str) -> dict[str, list]:
    return json.loads(gzip.decompress(base64.b64decode(s)).decode("utf-8"))
