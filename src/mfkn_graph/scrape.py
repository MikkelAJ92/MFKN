"""Scraper: henter MFKN-afgørelser fra portalens JSON-API til data/raw/{id}.json."""
from __future__ import annotations

import argparse
import json
import logging
import os
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

import httpx

from . import config

log = logging.getLogger(__name__)

PAGE_SIZE = 100
MIN_INTERVAL = 1.0
MAX_ATTEMPTS = 5
TIMEOUT = 60.0


def make_client(**kwargs) -> httpx.Client:
    return httpx.Client(
        headers={"User-Agent": config.USER_AGENT, "Accept": "application/json"},
        timeout=TIMEOUT,
        **kwargs,
    )


class Fetcher:
    """Pæn HTTP-klient: ét kald ad gangen, ≥ min_interval mellem kald, retry med backoff."""

    def __init__(
        self,
        client: httpx.Client | None = None,
        min_interval: float = MIN_INTERVAL,
        max_attempts: int = MAX_ATTEMPTS,
        backoff_base: float = 2.0,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.client = client or make_client()
        self.min_interval = min_interval
        self.max_attempts = max_attempts
        self.backoff_base = backoff_base
        self._sleep = sleep
        self._clock = clock
        self._last: float | None = None

    def _throttle(self) -> None:
        if self._last is not None:
            wait = self.min_interval - (self._clock() - self._last)
            if wait > 0:
                self._sleep(wait)
        self._last = self._clock()

    def request(self, method: str, url: str, **kwargs) -> dict:
        for attempt in range(1, self.max_attempts + 1):
            self._throttle()
            try:
                resp = self.client.request(method, url, **kwargs)
                if resp.status_code == 429 or resp.status_code >= 500:
                    raise httpx.HTTPStatusError(
                        f"HTTP {resp.status_code}", request=resp.request, response=resp
                    )
                resp.raise_for_status()
                return resp.json()
            except (httpx.TransportError, httpx.HTTPStatusError) as exc:
                retryable = isinstance(exc, httpx.TransportError) or (
                    exc.response.status_code == 429 or exc.response.status_code >= 500
                )
                if not retryable or attempt == self.max_attempts:
                    raise
                delay = self.backoff_base ** (attempt - 1)
                if isinstance(exc, httpx.HTTPStatusError):
                    ra = exc.response.headers.get("Retry-After")
                    if ra and ra.isdigit():
                        delay = max(delay, float(ra))
                log.warning("%s %s fejlede (%s), forsøg %d/%d, venter %.1f s",
                            method, url, exc, attempt, self.max_attempts, delay)
                self._sleep(delay)
        raise RuntimeError("urørlig")  # pragma: no cover

    def search(self, category_id: str, skip: int, size: int = PAGE_SIZE) -> dict:
        body = {
            "categories": [{"id": category_id, "title": config.LOVOMRAADER.get(category_id, "")}],
            "query": "",
            "sort": "Descending",
            "types": ["ruling"],
            "skip": skip,
            "size": size,
        }
        return self.request("POST", config.API_URL + "/search", json=body)

    def publication(self, pub_id: str) -> dict:
        return self.request("GET", f"{config.API_URL}/publication/{pub_id}")


def fetch_one(id: str, fetcher: Fetcher | None = None) -> dict:
    """Hent én afgørelse via /api/publication/{id}."""
    f = fetcher or Fetcher()
    return f.publication(id)


# --- filer -----------------------------------------------------------------

def _path(raw_dir: Path, pub_id: str) -> Path:
    return raw_dir / f"{pub_id}.json"


def _load(raw_dir: Path, pub_id: str) -> dict | None:
    p = _path(raw_dir, pub_id)
    if not p.exists():
        return None
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


def _write_atomic(path: Path, obj: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + f".tmp{os.getpid()}")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, path)


def save_publication(pub: dict, lovomraade_id: str, raw_dir: Path) -> str:
    """Gem afgørelsen; fletter _lovomraade_ids med en evt. eksisterende fil.

    Returnerer "ny", "opdateret" eller "uændret".
    """
    existing = _load(raw_dir, pub["id"])
    ids = list(existing.get("_lovomraade_ids", [])) if existing else []
    if lovomraade_id not in ids:
        ids.append(lovomraade_id)
    obj = {k: v for k, v in pub.items() if k not in ("highlights", "_hentet", "_lovomraade_ids")}
    obj["_lovomraade_ids"] = ids
    if existing is not None:
        old = {k: v for k, v in existing.items() if k != "_hentet"}
        if old == obj:
            return "uændret"
    obj["_hentet"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    _write_atomic(_path(raw_dir, pub["id"]), obj)
    return "ny" if existing is None else "opdateret"


# --- høst --------------------------------------------------------------------

def scrape(
    full: bool = False,
    lovomraader: list[str] | None = None,
    limit: int | None = None,
    fetcher: Fetcher | None = None,
    raw_dir: Path | None = None,
) -> dict:
    """Høst afgørelser pr. lovområde. Returnerer statistik.

    full=False: stop pr. lovområde når en hel side kun har id'er der allerede ligger
    i raw_dir med samme lovområde-id. limit: max antal afgørelser pr. lovområde.
    """
    raw_dir = Path(raw_dir) if raw_dir else config.RAW_DIR
    raw_dir.mkdir(parents=True, exist_ok=True)
    f = fetcher or Fetcher()
    ids = lovomraader or list(config.LOVOMRAADER)
    t0 = time.monotonic()
    stats: dict = {"lovomraader": {}, "unikke_id": set(), "nye": 0, "opdaterede": 0}

    for lid in ids:
        navn = config.LOVOMRAADER.get(lid, lid)
        s = {"navn": navn, "totalCount": None, "hentet": 0, "nye": 0, "opdaterede": 0,
             "stoppet_inkrementelt": False}
        stats["lovomraader"][lid] = s
        skip = 0
        while True:
            data = f.search(lid, skip)
            if s["totalCount"] is None:
                s["totalCount"] = data.get("totalCount")
            pubs = data.get("publications") or []
            if not pubs:
                break
            all_known = True
            for pub in pubs:
                if limit is not None and s["hentet"] >= limit:
                    break
                prev = _load(raw_dir, pub["id"])
                if not (prev and lid in prev.get("_lovomraade_ids", [])):
                    all_known = False
                res = save_publication(pub, lid, raw_dir)
                s["hentet"] += 1
                stats["unikke_id"].add(pub["id"])
                if res == "ny":
                    s["nye"] += 1
                elif res == "opdateret":
                    s["opdaterede"] += 1
            log.info("%s: %d/%s hentet (%d nye, %d opdaterede)", navn, s["hentet"],
                     s["totalCount"], s["nye"], s["opdaterede"])
            if limit is not None and s["hentet"] >= limit:
                break
            if not full and all_known:
                s["stoppet_inkrementelt"] = True
                log.info("%s: hel side allerede kendt, stopper", navn)
                break
            skip += len(pubs)
            if s["totalCount"] is not None and skip >= s["totalCount"]:
                break
        stats["nye"] += s["nye"]
        stats["opdaterede"] += s["opdaterede"]

    stats["unikke"] = len(stats["unikke_id"])
    del stats["unikke_id"]
    stats["sekunder"] = round(time.monotonic() - t0, 1)
    log.info("Færdig: %s", json.dumps(stats, ensure_ascii=False))
    return stats


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Hent MFKN-afgørelser til data/raw/")
    ap.add_argument("--full", action="store_true", help="hent alt (ingen inkrementelt stop)")
    ap.add_argument("--limit", type=int, default=None, help="max antal pr. lovområde")
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    stats = scrape(full=args.full, limit=args.limit)
    print(json.dumps(stats, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
