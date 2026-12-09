"""Semantisk søgning i `(:Tekstafsnit)` via Neo4j-vektorindeks (TOOL_DESIGN §4).

    semantic("lugtgener fra biogasanlæg", k=10, lovomraade="Miljøbeskyttelsesloven", fra_dato="2018-01-01")
    -> [{"afgoerelse_id": str, "score": float, "uddrag": [{"overskrift", "sektionstype", "tekst", "score"}]}]

Resultatet er aggregeret pr. afgørelse (bedste afsnits score; op til 2 bedste uddrag ≤ 400 tegn),
sorteret efter score faldende. Kun læseadgang.
"""
from __future__ import annotations

import re

from .. import config
from .embed import FULLTEXT_INDEX, VECTOR_INDEX, embed_query

UDDRAG_MAX = 400
UDDRAG_PR_AFG = 2
RRF_K = 60


class EmbeddingError(RuntimeError):
    """Grafen mangler embeddings, eller de er lavet med en anden model end config."""


_CYPHER = """
CALL db.index.vector.queryNodes($index, $n, $vec) YIELD node, score
MATCH (node)-[:I_AFGOERELSE]->(a:Afgoerelse)
WHERE ($typer IS NULL OR node.sektionstype IN $typer)
  AND ($fra IS NULL OR a.dato >= date($fra))
  AND ($til IS NULL OR a.dato <= date($til))
  AND ($lov IS NULL OR EXISTS { (a)-[:I_LOVOMRAADE]->(l:Lovomraade) WHERE toLower(l.navn) CONTAINS $lov })
  AND ($lovs IS NULL OR EXISTS { (a)-[:I_LOVOMRAADE]->(l2:Lovomraade) WHERE l2.navn IN $lovs })
  AND ($emner IS NULL OR EXISTS { (a)-[:HAR_EMNE]->(e:Emne) WHERE e.navn IN $emner })
  AND ($udfald IS NULL OR EXISTS { (a)-[:HAR_UDFALD]->(u:Udfald) WHERE u.navn IN $udfald })
  AND ($myn IS NULL OR EXISTS { (a)-[:PAAKLAGET_AFGOERELSE_FRA]->(m:Myndighed) WHERE m.key IN $myn })
RETURN node.id AS id, a.id AS afg, node.overskrift AS overskrift, node.sektionstype AS sektionstype,
       node.tekst AS tekst, score
ORDER BY score DESC
"""

_CYPHER_FT = """
CALL db.index.fulltext.queryNodes($index, $q, {limit: $n}) YIELD node, score
MATCH (node)-[:I_AFGOERELSE]->(a:Afgoerelse)
WHERE ($typer IS NULL OR node.sektionstype IN $typer)
  AND ($fra IS NULL OR a.dato >= date($fra))
  AND ($til IS NULL OR a.dato <= date($til))
  AND ($lov IS NULL OR EXISTS { (a)-[:I_LOVOMRAADE]->(l:Lovomraade) WHERE toLower(l.navn) CONTAINS $lov })
  AND ($lovs IS NULL OR EXISTS { (a)-[:I_LOVOMRAADE]->(l2:Lovomraade) WHERE l2.navn IN $lovs })
  AND ($emner IS NULL OR EXISTS { (a)-[:HAR_EMNE]->(e:Emne) WHERE e.navn IN $emner })
  AND ($udfald IS NULL OR EXISTS { (a)-[:HAR_UDFALD]->(u:Udfald) WHERE u.navn IN $udfald })
  AND ($myn IS NULL OR EXISTS { (a)-[:PAAKLAGET_AFGOERELSE_FRA]->(m:Myndighed) WHERE m.key IN $myn })
RETURN node.id AS id, a.id AS afg, node.overskrift AS overskrift, node.sektionstype AS sektionstype,
       node.tekst AS tekst, score
ORDER BY score DESC
"""

_checked: set[tuple[int, str]] = set()


def _lucene(q: str) -> str:
    toks = re.findall(r"[\wæøåÆØÅ]{3,}", q)
    return " OR ".join(toks)


def _check_meta(session, driver_id: int) -> None:
    key = (driver_id, config.EMBEDDING_MODEL)
    if key in _checked:
        return
    rec = session.run("MATCH (m:Meta {key:'embedding'}) RETURN properties(m) AS p").single()
    meta = rec["p"] if rec else None
    if meta is None:
        raise EmbeddingError("Ingen embeddings i grafen. Kør `mfkn-graph embed` først.")
    if meta.get("model") != config.EMBEDDING_MODEL:
        raise EmbeddingError(
            f"Grafens embeddings er lavet med '{meta.get('model')}', men config.EMBEDDING_MODEL er "
            f"'{config.EMBEDDING_MODEL}'. Sæt MFKN_EMBEDDING_MODEL til grafens model eller kør `mfkn-graph embed` "
            "for at bygge om.")
    _checked.add(key)


def _trim(text: str, n: int = UDDRAG_MAX) -> str:
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) <= n:
        return text
    cut = text.rfind(" ", 0, n - 1)
    return text[: cut if cut > n // 2 else n - 1].rstrip(" ,;:") + "…"


def _run(session, cypher: str, n: int, params: dict) -> list[dict]:
    return [r.data() for r in session.run(cypher, n=n, **params)]


def semantic(query: str, k: int = 10, lovomraade: str | None = None, fra_dato: str | None = None,
             til_dato: str | None = None, sektionstyper: list[str] | None = None, driver=None,
             hybrid: bool = True, lovomraader: list[str] | None = None, emner: list[str] | None = None,
             udfald: list[str] | None = None, myndigheder: list[str] | None = None) -> list[dict]:
    """Find afgørelser hvis tekstafsnit ligner `query`.

    lovomraade: delstreng af lovområdets navn (case-insensitiv), fx "miljøbeskyttelse".
    lovomraader/emner/udfald/myndigheder: eksakte lister af lovområde-navne, emne-navne, udfald-navne, myndighed-keys.
    fra_dato/til_dato: ISO-datoer "ÅÅÅÅ-MM-DD" (afgørelsens dato, inklusive).
    sektionstyper: delmængde af chunking.SEKTIONSTYPER, fx ["naevnets_vurdering"].
    hybrid: kombinér vektorsøgning med fuldtekst (dansk analyzer) via reciprocal rank fusion (default; måling i
    docs/EMBEDDING_EVAL.md). Med hybrid=False er score vektorindeksets cosinus-score (0-1), med hybrid=True
    RRF-score skaleret til maks. 1,0 (kun sammenlignelig inden for ét kald).
    """
    from neo4j import READ_ACCESS, GraphDatabase

    query = (query or "").strip()
    if not query:
        return []
    k = max(1, int(k))
    own = driver is None
    if own:
        driver = GraphDatabase.driver(config.NEO4J_URI, auth=(config.NEO4J_USER, config.NEO4J_PASSWORD))
    try:
        with driver.session(database=config.NEO4J_DATABASE, default_access_mode=READ_ACCESS) as s:
            _check_meta(s, id(driver))
            vec = embed_query(query)
            filt = {
                "typer": list(sektionstyper) if sektionstyper else None,
                "fra": fra_dato or None,
                "til": til_dato or None,
                "lov": lovomraade.lower() if lovomraade else None,
                "lovs": list(lovomraader) if lovomraader else None,
                "emner": list(emner) if emner else None,
                "udfald": list(udfald) if udfald else None,
                "myn": list(myndigheder) if myndigheder else None,
            }
            filtered = any(v is not None for v in filt.values())
            n = k * 8
            while True:
                rows = _run(s, _CYPHER, n, {"index": VECTOR_INDEX, "vec": vec, **filt})
                if hybrid:
                    ft = _lucene(query)
                    ft_rows = _run(s, _CYPHER_FT, n, {"index": FULLTEXT_INDEX, "q": ft, **filt}) if ft else []
                    rows = _rrf(rows, ft_rows)
                ndocs = len({r["afg"] for r in rows})
                # filtre kan tømme kandidatlisten: udvid til der er nok afgørelser (eller 3000 kandidater)
                if ndocs >= k or not filtered or n >= 3000:
                    break
                n *= 4
    finally:
        if own:
            driver.close()

    by_afg: dict[str, dict] = {}
    for r in rows:  # rows er sorteret efter score
        e = by_afg.setdefault(r["afg"], {"afgoerelse_id": r["afg"], "score": round(float(r["score"]), 4), "uddrag": []})
        if len(e["uddrag"]) < UDDRAG_PR_AFG:
            e["uddrag"].append({"overskrift": r["overskrift"], "sektionstype": r["sektionstype"],
                                "tekst": _trim(r["tekst"]), "score": round(float(r["score"]), 4)})
    return sorted(by_afg.values(), key=lambda e: -e["score"])[:k]


def _rrf(vec_rows: list[dict], ft_rows: list[dict]) -> list[dict]:
    """Reciprocal rank fusion på afsnitsniveau. Score skaleres så et afsnit der er nr. 1 i begge lister får 1.0."""
    scores: dict[str, float] = {}
    rec: dict[str, dict] = {}
    for rows in (vec_rows, ft_rows):
        for rank, r in enumerate(rows, 1):
            scores[r["id"]] = scores.get(r["id"], 0.0) + 1.0 / (RRF_K + rank)
            rec.setdefault(r["id"], r)
    norm = 2.0 / (RRF_K + 1)
    out = [{**rec[i], "score": sc / norm} for i, sc in scores.items()]
    return sorted(out, key=lambda r: -r["score"])
