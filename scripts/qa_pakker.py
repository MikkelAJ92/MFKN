"""Byg kontrolpakker til kvalitetskontrol af praksislinjer (ingen API-kald).

    python scripts/qa_pakker.py UDMAPPE [--antal 34] [--seed 7] [--ids pl-…,pl-…] [--afloeser match.json]

Stikprøven er (1) linjer med en tidligere rettelse i data/llm/qa/rettelser.json, og (2) en stratificeret stikprøve af faste praksislinjer (ikke dubletter), fordelt på antal
afgørelser. For hver linje skrives UDMAPPE/linje_NN.md med linjen som i data/llm/praksislinjer, den tidligere
kontrol (hvis nogen) og alle kilder (retsspørgsmål med svar, praksisudsagn, citat og afgørende fakta) samt stien til
afgørelsens fulde tekst. UDMAPPE/stikproeve.json beskriver stikprøven, med gruppens input_hash til rettelser.json.
Er trin 2 kørt igen, er linjerne omnummereret: giv da `--afloeser` en JSON-fil {ny_id: gammel_id} (fx fundet via
fælles kilder og titel), så den tidligere kontrol følger med den nye linje.
"""
from __future__ import annotations

import argparse
import json
import random
import sys
from pathlib import Path

ROD = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROD / "src"))

from mfkn_graph import config  # noqa: E402
from mfkn_graph.praksis import rettelser as ret  # noqa: E402
from mfkn_graph.tools import db  # noqa: E402

PL_DIR = config.LLM_DIR / "praksislinjer"


def linjer_fra_filer() -> dict[str, tuple[dict, dict]]:
    ud = {}
    for f in sorted(PL_DIR.glob("pl-*.json")):
        g = json.loads(f.read_text())
        for l in g.get("linjer") or []:
            ud[l["id"]] = (l, g)
    return ud


def kilder(lid: str) -> list[dict]:
    return db.read("""
MATCH (p:Praksislinje {id: $id})-[b:BASERET_PAA]->(r:Retsspoergsmaal)-[:I_AFGOERELSE]->(a:Afgoerelse)
RETURN b.rolle AS rolle, r.id AS rs, r.spoergsmaal AS spoergsmaal, r.svar AS svar, r.praksisudsagn AS praksisudsagn,
       r.citat AS citat, r.afgoerende_fakta AS afgoerende_fakta, r.bestemmelser_tekst AS bestemmelser,
       a.id AS afg, toString(a.dato) AS dato, a.jnr AS jnr, a.titel AS titel
ORDER BY CASE b.rolle WHEN 'ledende' THEN 0 WHEN 'stoettende' THEN 1 ELSE 2 END, a.dato""", id=lid)


def pakke(nr: int, lid: str, l: dict, g: dict, tidl: dict | None) -> str:
    vis = {k: l.get(k) for k in ("titel", "gaeldende_praksis", "udvikling", "styrke", "aktualitet",
                                 "aktualitet_begrundelse") if k in l}
    dele = [f"# linje_{nr:02d}: {lid}", f"Gruppe: {g['gruppe'].get('navn')}", ""]
    if tidl:
        dele += ["## Tidligere kontrol (af en ældre version af linjen; teksten er siden skrevet om)",
                 f"Vurdering: {tidl.get('vurdering')}. {tidl.get('begrundelse')}",
                 "Rettede felter dengang: " + (", ".join(sorted(tidl.get("felter") or {})) or "ingen"), ""]
    dele += ["## Linjen (skal kontrolleres)", json.dumps(vis, ensure_ascii=False, indent=1), "", "## Kilder", ""]
    for k in kilder(lid):
        dele += [f"### {k['rolle']}: {k['rs']}",
                 f"Afgørelse: {k['dato']} · {k['jnr']} · {k['titel']}",
                 f"Fuld tekst: data/raw/{k['afg']}.json (felt body, HTML) – søg med scripts/qa_fuldtekst.py",
                 json.dumps({x: k[x] for x in ("spoergsmaal", "svar", "praksisudsagn", "citat", "afgoerende_fakta",
                                                "bestemmelser")}, ensure_ascii=False, indent=1), ""]
    return "\n".join(dele)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("ud", type=Path)
    ap.add_argument("--antal", type=int, default=34)
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--ids", default="")
    ap.add_argument("--afloeser", type=Path)
    a = ap.parse_args()
    filer = linjer_fra_filer()
    tidligere = {r["id"]: r for r in ret.laes()}
    afl = json.loads(a.afloeser.read_text()) if a.afloeser else {i: i for i in tidligere}
    tidl_for = {ny: tidligere[gl] for ny, gl in afl.items() if gl in tidligere}
    if a.ids:
        valgt = [x for x in a.ids.split(",") if x]
    else:
        valgt = sorted(i for i in tidl_for if i in filer)
        meta = {r["id"]: r for r in db.read(
            "MATCH (p:Praksislinje) WHERE p.styrke = 'fast_praksis' AND p.dublet_af IS NULL "
            "RETURN p.id AS id, p.antal_afgoerelser AS n")}
        pulje = sorted((i for i in meta if i in filer and i not in tidl_for), key=lambda i: (meta[i]["n"] or 0, i))
        rnd = random.Random(a.seed)
        lag = [pulje[k * len(pulje) // 3:(k + 1) * len(pulje) // 3] for k in range(3)]
        for k, lg in enumerate(lag):
            valgt += sorted(rnd.sample(lg, a.antal // 3 + (1 if k < a.antal % 3 else 0)))
    a.ud.mkdir(parents=True, exist_ok=True)
    beskr = []
    for nr, lid in enumerate(valgt, 1):
        l, g = filer[lid]
        (a.ud / f"linje_{nr:02d}.md").write_text(pakke(nr, lid, l, g, tidl_for.get(lid)))
        beskr.append({"fil": f"linje_{nr:02d}.md", "id": lid, "gruppe": g["id"], "input_hash": g.get("input_hash"),
                      "styrke": l.get("styrke"), "tidligere_kontrol": tidl_for.get(lid, {}).get("vurdering"),
                      "afloeser": afl.get(lid) if lid in tidl_for else None})
    (a.ud / "stikproeve.json").write_text(json.dumps(beskr, ensure_ascii=False, indent=1))
    print(f"{len(valgt)} pakker i {a.ud}")


if __name__ == "__main__":
    main()
