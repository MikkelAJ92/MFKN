"""Embeddings (fastembed, lokal ONNX) og indlæsning af `(:Tekstafsnit)` i Neo4j (TOOL_DESIGN §4).

    get_model() · embed_passages(texts) · embed_query(text) · embed_all(...)

Skriver `(:Tekstafsnit {id, afgoerelse_id, nr, overskrift, sektionstype, tekst, embedding})
-[:I_AFGOERELSE]->(:Afgoerelse)`, vektorindeks `tekstafsnit_embedding`, fuldtekstindeks
`tekstafsnit_tekst` (dansk) og `(:Meta {key:'embedding'})` med modelnavn/dimension. Sletter aldrig andet
end Tekstafsnit-noder (og kun ved modelskift).
"""
from __future__ import annotations

import json
import logging
import time
from functools import lru_cache
from pathlib import Path
from typing import Iterable, Iterator

from .. import config
from .chunking import Chunk, chunk_afgoerelse

log = logging.getLogger(__name__)

VECTOR_INDEX = "tekstafsnit_embedding"
FULLTEXT_INDEX = "tekstafsnit_tekst"


def _is_e5(model: str) -> bool:
    return "e5" in model.lower().split("/")[-1]


@lru_cache(maxsize=2)
def get_model(name: str | None = None):
    """Cachet `fastembed.TextEmbedding` (hentes første gang til fastembeds cache, derefter offline)."""
    from fastembed import TextEmbedding

    name = name or config.EMBEDDING_MODEL
    model = TextEmbedding(name)
    if config.EMBEDDING_MAX_LENGTH:
        try:
            model.model.tokenizer.enable_truncation(max_length=config.EMBEDDING_MAX_LENGTH)
        except Exception:  # pragma: no cover - afhænger af fastembed-version
            log.warning("kunne ikke sætte max_length på tokenizer")
    return model


def passage_text(c: Chunk) -> str:
    """Teksten der embeddes for et stykke: seneste overskrift + brødtekst."""
    h = c.overskrift.split(" > ")[-1] if c.overskrift else ""
    return f"{h}\n{c.tekst}" if h else c.tekst


CACHE_FIL = config.DATA_DIR / "cache" / "embeddings.sqlite"
_CACHE_DEL = 512  # beregnede vektorer gemmes i cachen for hver så mange tekster (overlever afbrydelser)


def _cache():
    """SQLite-cache {sha1(model, tekst): float32-vektor}. None hvis den ikke kan åbnes."""
    import sqlite3

    try:
        CACHE_FIL.parent.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(CACHE_FIL)
        db.execute("CREATE TABLE IF NOT EXISTS emb (k TEXT PRIMARY KEY, v BLOB)")
        return db
    except Exception as e:  # pragma: no cover - fx skrivebeskyttet disk
        log.warning("embedding-cache kan ikke bruges: %s", e)
        return None


def embed_passages(texts: list[str], batch_size: int = 32, model: str | None = None) -> list[list[float]]:
    """Embeddings for tekster. Allerede beregnede vektorer hentes fra en cache på disken (data/cache), så en
    afbrudt eller gentaget kørsel (load-praksis, embed) kun beregner det, der mangler."""
    import hashlib

    import numpy as np

    name = model or config.EMBEDDING_MODEL
    pre = "passage: " if _is_e5(name) else ""
    keys = [hashlib.sha1(f"{name}\0{pre}{t}".encode("utf-8")).hexdigest() for t in texts]
    db = _cache()
    fundet: dict[str, list[float]] = {}
    if db is not None:
        unikke = list(dict.fromkeys(keys))
        for i in range(0, len(unikke), 900):
            del_ = unikke[i:i + 900]
            for k, v in db.execute(f"SELECT k, v FROM emb WHERE k IN ({','.join('?' * len(del_))})", del_):
                fundet[k] = np.frombuffer(v, dtype=np.float32).tolist()
    mangler = [(k, t) for k, t in dict(zip(keys, texts)).items() if k not in fundet]
    if mangler:
        log.info("embeddings: %d fra cache, %d beregnes", len(fundet), len(mangler))
        m = get_model(name)
        for i in range(0, len(mangler), _CACHE_DEL):
            del_ = mangler[i:i + _CACHE_DEL]
            vecs = [np.asarray(v, dtype=np.float32) for v in m.embed([pre + t for _, t in del_], batch_size=batch_size)]
            for (k, _), v in zip(del_, vecs):
                fundet[k] = v.tolist()
            if db is not None:
                db.executemany("INSERT OR REPLACE INTO emb VALUES (?, ?)", [(k, v.tobytes()) for (k, _), v in zip(del_, vecs)])
                db.commit()
    if db is not None:
        db.close()
    return [fundet[k] for k in keys]


def embed_query(text: str, model: str | None = None) -> list[float]:
    name = model or config.EMBEDDING_MODEL
    pre = "query: " if _is_e5(name) else ""
    return next(iter(get_model(name).embed([pre + text]))).tolist()


def embedding_dim(model: str | None = None) -> int:
    return len(embed_query("test", model))


# --------------------------------------------------------------------------- Neo4j

def _driver(uri, user, password):
    from neo4j import GraphDatabase

    return GraphDatabase.driver(uri or config.NEO4J_URI, auth=(user or config.NEO4J_USER,
                                                              password or config.NEO4J_PASSWORD))


def ensure_indexes(session, dim: int) -> None:
    session.run("CREATE CONSTRAINT tekstafsnit_id IF NOT EXISTS FOR (t:Tekstafsnit) REQUIRE t.id IS UNIQUE").consume()
    session.run("CREATE CONSTRAINT meta_key IF NOT EXISTS FOR (m:Meta) REQUIRE m.key IS UNIQUE").consume()
    session.run("CREATE INDEX tekstafsnit_afg IF NOT EXISTS FOR (t:Tekstafsnit) ON (t.afgoerelse_id)").consume()
    session.run("CREATE INDEX tekstafsnit_sektionstype IF NOT EXISTS FOR (t:Tekstafsnit) ON (t.sektionstype)").consume()
    session.run(
        "CREATE INDEX tekstafsnit_afg_sek IF NOT EXISTS FOR (t:Tekstafsnit) ON (t.afgoerelse_id, t.sektionstype)"
    ).consume()
    session.run(
        f"CREATE VECTOR INDEX {VECTOR_INDEX} IF NOT EXISTS FOR (t:Tekstafsnit) ON (t.embedding) "
        "OPTIONS {indexConfig: {`vector.dimensions`: $dim, `vector.similarity_function`: 'cosine'}}",
        dim=dim).consume()
    session.run(
        f"CREATE FULLTEXT INDEX {FULLTEXT_INDEX} IF NOT EXISTS FOR (t:Tekstafsnit) ON EACH [t.tekst] "
        "OPTIONS {indexConfig: {`fulltext.analyzer`: 'danish'}}").consume()


def _reset_tekstafsnit(session) -> None:
    """Slet KUN Tekstafsnit-noder og vektorindekset (ved modelskift)."""
    session.run(f"DROP INDEX {VECTOR_INDEX} IF EXISTS").consume()
    session.run("MATCH (t:Tekstafsnit) CALL (t) { DETACH DELETE t } IN TRANSACTIONS OF 5000 ROWS").consume()


_WRITE = """
UNWIND $rows AS row
MATCH (a:Afgoerelse {id: row.afgoerelse_id})
MERGE (t:Tekstafsnit {id: row.id})
SET t.afgoerelse_id = row.afgoerelse_id, t.nr = row.nr, t.overskrift = row.overskrift,
    t.sektionstype = row.sektionstype, t.tekst = row.tekst
WITH t, a, row
CALL db.create.setNodeVectorProperty(t, 'embedding', row.embedding)
MERGE (t)-[:I_AFGOERELSE]->(a)
RETURN count(t) AS n
"""


def _iter_raw(raw_dir: Path) -> Iterator[tuple[str, str]]:
    for f in sorted(Path(raw_dir).glob("*.json")):
        r = json.loads(f.read_text(encoding="utf-8"))
        if r.get("id") and r.get("body"):
            yield r["id"], r["body"]


def embed_all(raw_dir: Path | str = config.RAW_DIR, uri: str | None = None, user: str | None = None,
              password: str | None = None, database: str | None = None, batch_size: int = 256,
              only_missing: bool = True, limit: int | None = None) -> dict:
    """Chunk + embed alle afgørelser i `raw_dir` og skriv dem til Neo4j. Genoptagelig (only_missing)."""
    t0 = time.time()
    model_name = config.EMBEDDING_MODEL
    dim = embedding_dim(model_name)
    stats = {"model": model_name, "dim": dim, "afgoerelser": 0, "chunks": 0, "sprunget_over": 0, "uden_afgoerelse": 0}

    with _driver(uri, user, password) as driver, driver.session(database=database or config.NEO4J_DATABASE) as s:
        rec = s.run("MATCH (m:Meta {key:'embedding'}) RETURN properties(m) AS p").single()
        meta = rec["p"] if rec else None
        if meta and (meta.get("model") != model_name or meta.get("dim") != dim):
            log.warning("Embedding-model i grafen (%s, dim %s) afviger fra config (%s, dim %s): "
                        "sletter Tekstafsnit og vektorindeks og bygger om", meta.get("model"), meta.get("dim"), model_name, dim)
            _reset_tekstafsnit(s)
            only_missing = True  # alt er væk, så "kun manglende" = alle
        ensure_indexes(s, dim)

        done: set[str] = set()
        if only_missing:
            done = {r["id"] for r in s.run("MATCH (t:Tekstafsnit) RETURN DISTINCT t.afgoerelse_id AS id")}
        known = {r["id"] for r in s.run("MATCH (a:Afgoerelse) RETURN a.id AS id")}

        todo = []
        for afg_id, body in _iter_raw(Path(raw_dir)):
            if afg_id in done:
                stats["sprunget_over"] += 1
            elif afg_id not in known:
                stats["uden_afgoerelse"] += 1
            else:
                todo.append((afg_id, body))
        if limit:
            todo = todo[:limit]
        log.info("embed: %d afgørelser at behandle (%d allerede embeddet) med %s", len(todo), len(done), model_name)

        buf: list[Chunk] = []
        buf_docs = 0

        def flush() -> None:
            nonlocal buf, buf_docs
            if not buf:
                return
            vecs = embed_passages([passage_text(c) for c in buf], model=model_name)
            rows = [{"id": c.id, "afgoerelse_id": c.afgoerelse_id, "nr": c.nr, "overskrift": c.overskrift,
                     "sektionstype": c.sektionstype, "tekst": c.tekst, "embedding": v} for c, v in zip(buf, vecs)]
            for i in range(0, len(rows), 500):
                s.execute_write(lambda tx, part=rows[i:i + 500]: tx.run(_WRITE, rows=part).consume())
            stats["chunks"] += len(buf)
            stats["afgoerelser"] += buf_docs
            buf, buf_docs = [], 0
            el = time.time() - t0
            log.info("embed: %d afgørelser, %d chunks (%.1f chunks/s, %.0f min)", stats["afgoerelser"],
                     stats["chunks"], stats["chunks"] / max(el, 1e-9), el / 60)

        for afg_id, body in todo:
            cs = chunk_afgoerelse(afg_id, body)
            if not cs:
                continue
            buf.extend(cs)
            buf_docs += 1
            if len(buf) >= batch_size:  # en afgørelses chunks skrives altid i samme omgang
                flush()
        flush()

        s.run("CALL db.awaitIndexes(600)").consume()
        antal = s.run("MATCH (t:Tekstafsnit) RETURN count(t) AS n").single()["n"]
        s.run("MERGE (m:Meta {key:'embedding'}) SET m.model=$model, m.dim=$dim, m.antal=$antal, "
              "m.max_length=$ml, m.opdateret=datetime()", model=model_name, dim=dim, antal=antal,
              ml=config.EMBEDDING_MAX_LENGTH).consume()
        stats["tekstafsnit_i_alt"] = antal
    stats["sekunder"] = round(time.time() - t0, 1)
    return stats
