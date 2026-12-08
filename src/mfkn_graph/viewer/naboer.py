"""Semantiske naboer til viewerens Spørg-side og "Lignende afgørelser": beregnes én gang ved eksport ud fra de
embeddings, grafen allerede har (samme model for tekstafsnit, retsspørgsmål og praksislinjer), så siden kan
finde beslægtet praksis uden at køre en sprogmodel i browseren.

Afgørelsens vektor = gennemsnit af (normaliseret middel over tekstafsnit, normaliseret middel over
retsspørgsmål); har den kun det ene, bruges det. Praksislinjens vektor = dens egen embedding (titel + gældende
praksis). Naboer = højeste cosinus over en tærskel, uden den selv.
"""
from __future__ import annotations

from collections import defaultdict
from typing import Any

import numpy as np

from ..tools import db

K_AFG, K_PL = 8, 5  # antal naboer pr. type
# tærskler for cosinus. paraphrase-MiniLM giver høje værdier: medianen for bedste nabo er ca. 0,95 (afgørelse-
# afgørelse), 0,89 (linje-linje) og 0,81-0,87 på tværs; under tærsklerne er naboerne sjældent beslægtede.
MIN_AA, MIN_PP, MIN_AP = 0.80, 0.80, 0.70

_CHUNKS = "MATCH (t:Tekstafsnit) WHERE t.embedding IS NOT NULL RETURN t.afgoerelse_id AS a, t.embedding AS e"
_RS = ("MATCH (r:Retsspoergsmaal)-[:I_AFGOERELSE]->(a:Afgoerelse) WHERE r.embedding IS NOT NULL "
       "RETURN a.id AS a, r.embedding AS e")
_PL = "MATCH (p:Praksislinje) WHERE p.embedding IS NOT NULL RETURN p.id AS id, p.embedding AS e"


def _norm(m: np.ndarray) -> np.ndarray:
    n = np.linalg.norm(m, axis=-1, keepdims=True)
    return m / np.where(n == 0, 1, n)


def afg_vektorer(chunks: list[dict[str, Any]], rs: list[dict[str, Any]]) -> dict[str, np.ndarray]:
    grp: dict[str, list[np.ndarray]] = {}
    for navn, rader in (("c", chunks), ("r", rs)):
        acc: dict[str, list] = defaultdict(list)
        for x in rader:
            acc[x["a"]].append(x["e"])
        for a, l in acc.items():
            grp.setdefault(a, []).append(_norm(np.asarray(l, dtype="float32").mean(axis=0)))
    return {a: _norm(np.mean(l, axis=0)) for a, l in grp.items()}


def _top(sim: np.ndarray, k: int, mindst: float, selv: np.ndarray | None = None) -> list[list[list[int]]]:
    """sim: (n, m). Returnerer pr. række [[kolonne, cosinus*100], ...] sorteret, over tærsklen."""
    if selv is not None:
        sim = sim.copy()
        sim[selv[:, 0], selv[:, 1]] = -1
    k = min(k, sim.shape[1])
    if k <= 0:
        return [[] for _ in range(sim.shape[0])]
    idx = np.argpartition(-sim, k - 1, axis=1)[:, :k]
    ud = []
    for i, cols in enumerate(idx):
        cols = cols[np.argsort(-sim[i, cols])]
        ud.append([[int(j), int(round(float(sim[i, j]) * 100))] for j in cols if sim[i, j] >= mindst])
    return ud


def beregn(afg_ids: list[str], pl_ids: list[str], afg_vec: dict[str, np.ndarray],
           pl_vec: dict[str, np.ndarray]) -> dict[str, list]:
    """-> {"afg": [[afg-naboer], [pl-naboer]] pr. afgørelse, "pl": [[pl-naboer], [afg-naboer]] pr. linje}.
    Indeks følger listerne (= viewerens indeks). Elementer uden vektor får tomme lister. Ren funktion."""
    dim = next(iter(afg_vec.values()), next(iter(pl_vec.values()), np.zeros(1))).shape[0]
    A = np.zeros((len(afg_ids), dim), dtype="float32")
    P = np.zeros((len(pl_ids), dim), dtype="float32")
    for i, a in enumerate(afg_ids):
        if a in afg_vec:
            A[i] = afg_vec[a]
    for j, p in enumerate(pl_ids):
        if p in pl_vec:
            P[j] = _norm(np.asarray(pl_vec[p], dtype="float32"))
    diag_a = np.stack([np.arange(len(afg_ids))] * 2, axis=1)
    diag_p = np.stack([np.arange(len(pl_ids))] * 2, axis=1)
    AA, AP, PP = A @ A.T, A @ P.T, P @ P.T
    a_a, a_p = _top(AA, K_AFG, MIN_AA, diag_a), _top(AP, K_PL, MIN_AP)
    p_p, p_a = _top(PP, K_PL, MIN_PP, diag_p), _top(AP.T, K_AFG, MIN_AP)
    return {"afg": [[x, y] for x, y in zip(a_a, a_p)], "pl": [[x, y] for x, y in zip(p_p, p_a)]}


def hent_og_beregn(afg_ids: list[str], pl_ids: list[str]) -> dict[str, list]:
    afg_vec = afg_vektorer(db.read(_CHUNKS), db.read(_RS))
    pl_vec = {x["id"]: x["e"] for x in db.read(_PL)}
    return beregn(afg_ids, pl_ids, afg_vec, pl_vec)
