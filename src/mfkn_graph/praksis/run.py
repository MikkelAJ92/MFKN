"""Kørsel af trin 1 (`analyse`) og trin 2 (`praksislinjer`).

Lager (git-ignoreret, under config.LLM_DIR = data/llm):
  analyse/{afgoerelse-id}.json     rå svar + parsed + verifikation (status ok|fejl)
  praksislinjer/{gruppe-id}.json   resultat pr. gruppe/klynge (trin 2)
  batches.json                     batch-id'er (til --resume)
  fejl_analyse.json                seneste kørsels fejl (skema/refusal/max_tokens ...) til genkørsel
"""
from __future__ import annotations

import hashlib
import json
import logging
import random
import re
import time
from collections import defaultdict
from typing import Any, Callable

from pydantic import ValidationError

from .. import config
from . import llm, lovhistorik, prompts
from .inputs import AnalyseInput, alle_afgoerelser, byg_inputs
from .prompts import PROMPT_VERSION, PROMPT_VERSION_TRIN2
from .schema import Afgoerelsesanalyse, Praksislinjer, output_format
from .verify import berig_bestemmelser, parse_henvisninger, verificer_citat

log = logging.getLogger(__name__)

EFFORT_TRIN1 = "medium"
EFFORT_TRIN2 = "high"
_UUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", re.I)


# =========================================================================== udvælgelse

def _aartiet(d: Any) -> str:
    s = str(d or "")[:4]
    return f"{s[:3]}0'erne" if s.isdigit() else "ukendt"


def stratificeret_udtraek(afgoerelser: list[dict[str, Any]], n: int, seed: int = 42) -> list[str]:
    """Deterministisk, stratificeret udtræk: lovområde × årti × udfald.

    Lovområder uden for de fire største samles under 'øvrige'. Der vælges rundt mellem lovområder; inden for hvert
    lovområde rundt mellem (årti, udfald)-strata; inden for et stratum i en seedet tilfældig rækkefølge."""
    rng = random.Random(seed)
    cnt: dict[str, int] = defaultdict(int)
    for a in afgoerelser:
        for l in a.get("lovomraader") or []:
            cnt[l] += 1
    store = {l for l, _ in sorted(cnt.items(), key=lambda x: (-x[1], x[0]))[:4]}

    def lov(a: dict[str, Any]) -> str:
        ls = sorted(a.get("lovomraader") or [])
        pri = [l for l in ls if l in store]
        return pri[0] if pri else "øvrige"

    grupper: dict[str, dict[tuple[str, str], list[str]]] = defaultdict(lambda: defaultdict(list))
    for a in sorted(afgoerelser, key=lambda x: x["id"]):
        ud = sorted(a.get("udfald") or [])
        grupper[lov(a)][(_aartiet(a.get("dato")), ud[0] if ud else "ukendt")].append(a["id"])
    for g in grupper.values():
        for ids in g.values():
            rng.shuffle(ids)
    lov_orden = sorted(grupper, key=lambda l: (l == "øvrige", -sum(len(v) for v in grupper[l].values()), l))
    strata_orden = {l: rng.sample(sorted(grupper[l]), len(grupper[l])) for l in lov_orden}
    pos = {l: 0 for l in lov_orden}
    valgt: list[str] = []
    while len(valgt) < n and any(any(g) for l in lov_orden for g in grupper[l].values()):
        for l in lov_orden:
            if len(valgt) >= n:
                break
            keys = [k for k in strata_orden[l] if grupper[l].get(k)]
            if not keys:
                continue
            k = keys[pos[l] % len(keys)]
            pos[l] += 1
            valgt.append(grupper[l][k].pop())
    return valgt


def _opsl_ids(ids: list[str], alle: list[dict[str, Any]]) -> list[str]:
    """Id'er eller jnr -> afgørelses-id'er."""
    by_id = {a["id"] for a in alle}
    by_jnr = {j: a["id"] for a in alle for j in (a.get("jnr") or [])}
    ud, ukendte = [], []
    for x in ids:
        x = x.strip()
        if x in by_id:
            ud.append(x)
        elif x in by_jnr:
            ud.append(by_jnr[x])
        else:
            ukendte.append(x)
    if ukendte:
        raise ValueError(f"Ukendte afgørelser (id/jnr): {', '.join(ukendte)}")
    return list(dict.fromkeys(ud))


# =========================================================================== lager

def analyse_fil(afg_id: str):
    return llm.llm_dir("analyse", f"{afg_id}.json")


def er_gyldig(rec: dict[str, Any] | None, model: str, version: str = PROMPT_VERSION) -> bool:
    return bool(rec and rec.get("status") == "ok" and rec.get("model") == model and rec.get("prompt_version") == version)


def laes_analyser(kun_ok: bool = True) -> dict[str, dict[str, Any]]:
    out = {}
    d = llm.llm_dir("analyse")
    for f in sorted(d.glob("*.json")) if d.exists() else []:
        r = llm.laes_json(f)
        if r and (not kun_ok or r.get("status") == "ok"):
            out[r["id"]] = r
    return out


# =========================================================================== trin 1

def _requests_trin1(inputs: dict[str, AnalyseInput], model: str, max_tokens: int) -> dict[str, dict[str, Any]]:
    sys_ = prompts.system_blokke(prompts.SYSTEM_TRIN1)
    fmt = output_format(Afgoerelsesanalyse)
    return {i: llm.byg_request(model, sys_, prompts.bygg_bruger_trin1(inp), fmt, EFFORT_TRIN1, max_tokens)
            for i, inp in inputs.items()}


def _afg_meta(inp: AnalyseInput) -> dict[str, Any]:
    m = inp.metadata
    return {"jnr": m.get("jnr"), "dato": m.get("dato"), "titel": m.get("titel"), "url": m.get("url"),
            "udfald": m.get("udfald"), "lovomraader": m.get("lovomraader"), "emner": m.get("emner")}


def behandl_svar_trin1(inp: AnalyseInput, svar: llm.Svar, *, model: str, prompt_version: str,
                       batch_id: str | None, graf_opslag: bool = True) -> dict[str, Any]:
    """Svar -> lagerrecord (valideret med Pydantic, citater/bestemmelser verificeret)."""
    rec: dict[str, Any] = {"id": inp.id, "model": model, "prompt_version": prompt_version, "batch_id": batch_id,
                           "usage": svar.usage, "stop_reason": svar.stop_reason, "afgoerelse": _afg_meta(inp),
                           "kilde_tegn": len(inp.kilde_tekst), "fuld_tekst": inp.fuld_tekst,
                           "oprettet": time.strftime("%Y-%m-%dT%H:%M:%S")}
    if not svar.ok:
        rec.update(status="fejl", fejltype=svar.fejltype, fejl=svar.detalje)
        return rec
    rec["svar_tekst"] = svar.tekst
    try:
        a = Afgoerelsesanalyse.model_validate_json(svar.tekst)
    except ValidationError as e:
        rec.update(status="fejl", fejltype="skema", fejl=str(e)[:1500])
        return rec
    verif = []
    for rs in a.retsspoergsmaal:
        c = verificer_citat(rs.citat, inp.kilde_tekst)
        try:
            best = berig_bestemmelser(rs.bestemmelser, graf=graf_opslag)
        except Exception as e:  # noqa: BLE001 - grafen utilgængelig: bevar normalisering uden opslag
            log.warning("graf-opslag af bestemmelser fejlede: %s", e)
            best = berig_bestemmelser(rs.bestemmelser, graf=False)
        verif.append({"citat_verificeret": c.verificeret, "citat_metode": c.metode, "citat_aarsag": c.aarsag,
                      "citat_for_langt": c.for_langt, "bestemmelser": best,
                      "henvisninger": parse_henvisninger(rs.henviser_til)})
    rec.update(status="ok", analyse=a.model_dump(), verifikation=verif)
    return rec


def _vaelg_ids(ids, pilot, alle) -> list[str]:
    afg = alle_afgoerelser()
    if ids:
        return _opsl_ids(list(ids), afg)
    if pilot:
        return stratificeret_udtraek(afg, int(pilot))
    if alle:
        return [a["id"] for a in afg]
    raise ValueError("Angiv ids, pilot=N eller alle=True.")


def analyse(ids: list[str] | None = None, pilot: int | None = None, alle: bool = False, model: str | None = None,
            mode: str = "batch", yes: bool = False, client=None, resume: str | None = None, force: bool = False,
            lokalt: bool | None = None, max_tokens: int | None = None, graf_opslag: bool = True,
            sleep: Callable[[float], None] = time.sleep, maks_ventetid: float | None = None,
            out: Callable[[str], None] = print) -> dict[str, Any]:
    """Trin 1. Uden yes=True: print estimat og stop (intet API-kald ud over evt. count_tokens)."""
    model = model or config.PRAKSIS_MODEL
    max_tokens = max_tokens or config.ANALYSE_MAX_TOKENS
    llm.pris_for(model)

    if resume:
        rec = llm.hent_batch_rec(resume)
        if not rec:
            raise ValueError(f"Batch {resume} findes ikke i {llm.batches_fil()}")
        client = client or llm.make_client()
        out(f"Genoptager batch {resume} ({len(rec['custom_ids'])} afgørelser, model {rec['model']})")
        llm.vent_paa_batch(client, resume, sleep=sleep, maks_ventetid=maks_ventetid, out=out)
        inputs = byg_inputs(rec["custom_ids"])
        return _saml_trin1(client, [resume], inputs, rec["model"], rec["prompt_version"], graf_opslag, out)

    valgt = _vaelg_ids(ids, pilot, alle)
    todo = valgt
    if not force:
        todo = [i for i in valgt if not er_gyldig(llm.laes_json(analyse_fil(i)), model)]
    out(f"{len(valgt)} afgørelser valgt, {len(valgt) - len(todo)} har allerede gyldig analyse "
        f"({PROMPT_VERSION}, {model}); {len(todo)} skal analyseres.")
    if not todo:
        return {"valgt": len(valgt), "analyseret": 0, "fejl": {}}
    inputs = byg_inputs(todo)
    manglende = [i for i in todo if i not in inputs]
    if manglende:
        out(f"Advarsel: {len(manglende)} id'er findes ikke i grafen og springes over.")
    batch = mode == "batch"
    reqs = _requests_trin1(inputs, model, max_tokens)

    est_client = client
    if est_client is None and lokalt is not True and llm.har_api_adgang():
        est_client = llm.make_client()
    est = llm.estimer("trin 1 (analyse)", model, list(reqs.values()), config.OUTPUT_TOKENS_PR_AFGOERELSE, batch,
                      client=est_client, lokalt=lokalt)
    out(est.tekst())
    if not yes:
        out("Intet kørt. Tilføj --yes for at starte kørslen.")
        return {"valgt": len(valgt), "estimat": est.dict(), "afventer_bekraeftelse": True}
    client = client or est_client or llm.make_client()

    if not batch:
        return _direkte_trin1(client, inputs, reqs, model, graf_opslag, out)
    batch_ids = llm.opret_batches(client, reqs, trin="analyse", model=model, prompt_version=PROMPT_VERSION)
    out(f"Batches oprettet: {', '.join(batch_ids)} (genoptag med --resume <id>)")
    for b in batch_ids:
        llm.vent_paa_batch(client, b, sleep=sleep, maks_ventetid=maks_ventetid, out=out)
    return _saml_trin1(client, batch_ids, inputs, model, PROMPT_VERSION, graf_opslag, out)


def _gem_trin1(inp: AnalyseInput, svar: llm.Svar, model, version, batch_id, graf_opslag) -> dict[str, Any]:
    rec = behandl_svar_trin1(inp, svar, model=model, prompt_version=version, batch_id=batch_id, graf_opslag=graf_opslag)
    llm.skriv_json(analyse_fil(inp.id), rec)
    return rec


def _afslut_trin1(recs: list[dict[str, Any]], mangler: list[str], out) -> dict[str, Any]:
    fejl = {r["id"]: {"type": r.get("fejltype"), "detalje": r.get("fejl")} for r in recs if r["status"] == "fejl"}
    for i in mangler:
        fejl[i] = {"type": "intet_resultat", "detalje": "batchen indeholdt intet resultat for id'et"}
    llm.skriv_json(llm.llm_dir("fejl_analyse.json"), fejl)
    ok = [r for r in recs if r["status"] == "ok"]
    res = {"analyseret": len(ok), "fejl": fejl, "kvalitet": kvalitet(ok)}
    out(f"Færdig: {len(ok)} analyser gemt, {len(fejl)} fejl (kan genkøres: kør samme kommando igen).")
    for t in sorted({f['type'] for f in fejl.values()}):
        out(f"  {t}: {sum(1 for f in fejl.values() if f['type'] == t)}")
    q = res["kvalitet"]
    if q["retsspoergsmaal"]:
        out(f"  citater verificeret: {q['andel_citater_verificeret']:.1%} · afgørelser med ≥1 central: "
            f"{q['andel_med_central']:.1%} · bestemmelser koblet til grafen: {q['andel_bestemmelser_i_graf']:.1%}")
    return res


def _saml_trin1(client, batch_ids: list[str], inputs: dict[str, AnalyseInput], model: str, version: str,
                graf_opslag: bool, out) -> dict[str, Any]:
    """Hent resultater (vilkårlig rækkefølge, nøglet på custom_id), valider, verificér, gem."""
    recs: list[dict[str, Any]] = []
    set_: set[str] = set()
    for b in batch_ids:
        for cid, svar in llm.hent_resultater(client, b).items():
            inp = inputs.get(cid)
            if inp is None:
                log.warning("resultat for ukendt custom_id %s ignoreret", cid)
                continue
            set_.add(cid)
            recs.append(_gem_trin1(inp, svar, model, version, b, graf_opslag))
        llm.gem_batch(b, behandlet=True)
    return _afslut_trin1(recs, [i for i in inputs if i not in set_], out)


def _direkte_trin1(client, inputs, reqs, model, graf_opslag, out) -> dict[str, Any]:
    import anthropic

    recs = []
    for n, (i, p) in enumerate(reqs.items(), 1):
        try:
            svar = llm.laes_besked(llm.kald_direkte(client, p))
        except anthropic.APIError as e:
            svar = llm.Svar(False, "api_fejl", f"{type(e).__name__}: {str(e)[:300]}")
        recs.append(_gem_trin1(inputs[i], svar, model, PROMPT_VERSION, None, graf_opslag))
        out(f"  [{n}/{len(reqs)}] {i}: {recs[-1]['status']}")
    return _afslut_trin1(recs, [], out)


def kvalitet(recs: list[dict[str, Any]]) -> dict[str, Any]:
    """Automatiske tjek (design §5)."""
    n_rs = n_ver = n_best = n_best_graf = 0
    med_central = 0
    for r in recs:
        a = r["analyse"]
        if any(x["vaegt"] == "central" for x in a["retsspoergsmaal"]):
            med_central += 1
        for v in r["verifikation"]:
            n_rs += 1
            n_ver += bool(v["citat_verificeret"])
            for b in v["bestemmelser"]:
                n_best += 1
                n_best_graf += bool(b.get("i_graf"))
    return {"afgoerelser": len(recs), "retsspoergsmaal": n_rs,
            "andel_citater_verificeret": n_ver / n_rs if n_rs else 0.0,
            "andel_med_central": med_central / len(recs) if recs else 0.0,
            "andel_bestemmelser_i_graf": n_best_graf / n_best if n_best else 0.0}


# =========================================================================== trin 2

MAX_GRUPPE = 150


def klyngedel(vec, max_size: int = MAX_GRUPPE, seed: int = 0) -> list[list[int]]:
    """Bisekterende sfærisk k-means (cosine) indtil alle klynger ≤ max_size. Deterministisk. -> lister af indeks."""
    import numpy as np

    X = np.asarray(vec, dtype="float64")
    X = X / np.maximum(np.linalg.norm(X, axis=1, keepdims=True), 1e-12)
    rng = np.random.default_rng(seed)
    done: list[list[int]] = []
    stack = [np.arange(len(X))]
    while stack:
        idx = stack.pop()
        if len(idx) <= max_size:
            done.append(sorted(int(i) for i in idx))
            continue
        P = X[idx]
        a = int(rng.integers(len(idx)))
        b = int(np.argmin(P @ P[a]))
        cen = np.stack([P[a], P[b]])
        lab = np.argmax(P @ cen.T, axis=1)
        for _ in range(25):
            for k in (0, 1):
                if (lab == k).any():
                    c = P[lab == k].mean(axis=0)
                    cen[k] = c / max(np.linalg.norm(c), 1e-12)
            ny = np.argmax(P @ cen.T, axis=1)
            if (ny == lab).all():
                break
            lab = ny
        if lab.all() or not lab.any():  # degenereret: del på projektion
            order = np.argsort(P @ P[a])
            lab = np.zeros(len(idx), dtype=int)
            lab[order[len(idx) // 2:]] = 1
        stack.append(idx[lab == 0])
        stack.append(idx[lab == 1])
    return sorted(done, key=lambda g: g[0])


def _gruppe_id(navn: str) -> str:
    return "pl-" + hashlib.sha1(navn.encode("utf-8")).hexdigest()[:20]


def _gruppe_navn(typ: str, key: str) -> str:
    fam = lovhistorik.familie(key) if typ == "familie" else None
    return f"familie:{key} – {fam.navn}" if fam else f"{typ}:{key}"


def _rs_vektorer(tekster: dict[str, str], embed_fn=None) -> dict[str, Any]:
    """Embed hvert retsspørgsmål én gang (også når det står i flere grupper). Med standardmodellen gemmes vektorerne
    i data/cache/rs_embeddings.npz, nøglet på tekstens hash, så estimat og kørsel ikke embedder det samme to gange."""
    import numpy as np

    if embed_fn is not None:
        ids = list(tekster)
        return dict(zip(ids, embed_fn([tekster[i] for i in ids])))
    from ..search.embed import embed_passages

    sti = config.DATA_DIR / "cache" / f"rs_embeddings_{re.sub(r'[^A-Za-z0-9]+', '_', config.EMBEDDING_MODEL)}.npz"
    h = {i: hashlib.sha1(t.encode("utf-8")).hexdigest() for i, t in tekster.items()}
    cache: dict[str, Any] = {}
    if sti.exists():
        with np.load(sti) as z:
            cache = dict(zip(z["noegler"].tolist(), z["vektorer"]))
    mangler = sorted({h[i]: i for i in tekster if h[i] not in cache}.items())
    if mangler:
        log.info("trin 2: embedder %d retsspørgsmål (%d fra cache)", len(mangler), len(tekster) - len(mangler))
        for (k, _), v in zip(mangler, embed_passages([tekster[i] for _, i in mangler])):
            cache[k] = np.asarray(v, dtype="float32")
        sti.parent.mkdir(parents=True, exist_ok=True)
        tmp = sti.with_suffix(".tmp.npz")
        np.savez(tmp, noegler=np.array(list(cache)), vektorer=np.stack(list(cache.values())))
        tmp.replace(sti)
    return {i: cache[h[i]] for i in tekster}


TOLERANCE = 1.25  # stabil inddeling: en eksisterende gruppe/klynge må vokse hertil (× max_gruppe), før den deles om


def eksisterende_anker() -> dict[tuple[str, str], dict[int | None, set[str]]]:
    """Den inddeling, de gemte trin 2-resultater bygger på: {(type, key): {klynge (None = udelt): {rs-id}}}."""
    anker: dict[tuple[str, str], dict[int | None, set[str]]] = defaultdict(dict)
    for r in laes_praksislinjer(kun_ok=False):
        g = r.get("gruppe") or {}
        if g.get("type") and g.get("key") is not None and r.get("input_ids"):
            anker[(g["type"], g["key"])][g.get("klynge")] = set(r["input_ids"])
    return dict(anker)


def _stabil_inddeling(rids: list[str], gamle: dict[int | None, set[str]], vektorer, max_gruppe: int):
    """Fordel en gruppes udsagn efter den eksisterende inddeling: kendte udsagn bliver i deres klynge, nye lægges i
    den klynge, hvis centroide de ligner mest. -> (klynger som lister af indeks i rids, antal klynger) eller None,
    hvis den gamle inddeling ikke kan bruges (ingen overlap, eller en klynge vokser ud over tolerancen)."""
    import numpy as np

    if None in gamle:  # udelt gruppe: behold udelt, så længe den ikke er vokset for meget
        return ([list(range(len(rids)))], 0) if len(rids) <= max_gruppe * TOLERANCE else None
    nr = sorted(k for k in gamle if k is not None)
    if not nr or max(nr) != len(nr):
        return None
    hjem = {i: k for k in nr for i in gamle[k]}
    klynger: dict[int, list[int]] = {k: [] for k in nr}
    nye = []
    for j, i in enumerate(rids):
        (klynger[hjem[i]] if i in hjem else nye).append(j)
    if not any(klynger.values()):
        return None
    if nye:
        def norm(v):
            v = np.asarray(v, dtype="float64")
            return v / max(np.linalg.norm(v), 1e-12)
        cen = {k: norm(np.mean([norm(vektorer[rids[j]]) for j in m], axis=0)) for k, m in klynger.items() if m}
        for j in nye:
            v = norm(vektorer[rids[j]])
            klynger[max(cen, key=lambda k: float(cen[k] @ v))].append(j)
    if max(len(m) for m in klynger.values()) > max_gruppe * TOLERANCE:
        return None
    return [sorted(klynger[k]) for k in nr], len(nr)


def byg_grupper(analyser: dict[str, dict[str, Any]], min_udsagn: int = 3, embed_fn=None,
                max_gruppe: int = MAX_GRUPPE,
                anker: dict[tuple[str, str], dict[int | None, set[str]]] | None = None) -> list[dict[str, Any]]:
    """Gruppér retsspørgsmål efter lovfamilie (lovhistorik: samme regulering på tværs af reformer), ellers efter
    bestemmelse (dagældende lov), uden bestemmelse efter emne; klyngedel store grupper. Udsagn står kronologisk.

    Med `anker` (se `eksisterende_anker`) er inddelingen stabil: grupper og klynger, der allerede har et resultat,
    beholdes, og nye udsagn lægges ind i dem, så kun grupper med nye udsagn skal syntetiseres igen. Uden anker
    (eller når en gruppe er vokset ud over tolerancen) klyngedeles der forfra.

    -> [{id, navn, type, key, klynge, udsagn:[{id, afgoerelse_id, jnr, dato, udfald, spoergsmaal, svar, type,
    praksisudsagn, vaegt, citat_verificeret, afgoerende_fakta, praksisaendring, bestemmelser}]}]"""
    rader: dict[str, dict[str, Any]] = {}
    grp: dict[tuple[str, str], list[str]] = defaultdict(list)
    for afg_id, r in sorted(analyser.items()):
        meta = r.get("afgoerelse") or {}
        pa = r["analyse"].get("praksisaendring")
        for n, (rs, v) in enumerate(zip(r["analyse"]["retsspoergsmaal"], r["verifikation"]), 1):
            rid = f"{afg_id}#rs{n}"
            best = lovhistorik.tidsret_bestemmelser(v["bestemmelser"], meta.get("dato"))
            rader[rid] = {"id": rid, "afgoerelse_id": afg_id, "jnr": meta.get("jnr") or [], "dato": meta.get("dato"),
                          "udfald": meta.get("udfald") or [], "spoergsmaal": rs["spoergsmaal"], "svar": rs.get("svar"),
                          "type": rs.get("type"), "praksisudsagn": rs["praksisudsagn"], "vaegt": rs["vaegt"],
                          "citat_verificeret": bool(v["citat_verificeret"]), "afgoerende_fakta": rs["afgoerende_fakta"],
                          "praksisaendring": pa, "bestemmelser": rs.get("bestemmelser") or []}
            keys = list(dict.fromkeys(b["key"] for b in best if b.get("key")))
            if keys:
                for k in keys:
                    fam = lovhistorik.familie_for(k)
                    grp[("familie", fam.key) if fam else ("bestemmelse", k)].append(rid)
            else:
                for e in meta.get("emner") or []:
                    grp[("emne", e)].append(rid)
    anker = anker or {}
    store = {i for g, rids in grp.items() if len(set(rids)) > max_gruppe or len(anker.get(g, {})) > 1 for i in rids}
    vektorer = _rs_vektorer({i: f"{rader[i]['spoergsmaal']} {rader[i]['praksisudsagn']}" for i in sorted(store)},
                            embed_fn) if store else {}
    ud: list[dict[str, Any]] = []
    for (typ, key), rids in sorted(grp.items()):
        rids = sorted(dict.fromkeys(rids), key=lambda i: (str(rader[i]["dato"] or "9999"), i))  # kronologisk
        if len(rids) < min_udsagn:
            continue
        stabil = _stabil_inddeling(rids, anker[(typ, key)], vektorer, max_gruppe) if (typ, key) in anker else None
        if stabil and stabil[1] == 0:  # udelt gruppe, der stadig er inden for tolerancen
            navn = _gruppe_navn(typ, key)
            ud.append({"id": _gruppe_id(navn), "navn": navn, "type": typ, "key": key, "klynge": None,
                       "udsagn": [rader[i] for i in rids]})
            continue
        if stabil or len(rids) > max_gruppe:
            kl = stabil[0] if stabil else klyngedel([vektorer[i] for i in rids], max_gruppe)
            for j, idxs in enumerate(kl, 1):
                if not idxs:  # en klynge, hvis udsagn alle er forsvundet
                    continue
                idxs = sorted(idxs)  # rids er kronologiske, så indeksorden er kronologisk
                navn = f"{_gruppe_navn(typ, key)} (klynge {j}/{len(kl)})"
                ud.append({"id": _gruppe_id(navn), "navn": navn, "type": typ, "key": key, "klynge": j,
                           "udsagn": [rader[rids[i]] for i in idxs]})
        else:
            navn = _gruppe_navn(typ, key)
            ud.append({"id": _gruppe_id(navn), "navn": navn, "type": typ, "key": key, "klynge": None,
                       "udsagn": [rader[i] for i in rids]})
    return ud


def _lovskift_tekst(g: dict[str, Any]) -> str:
    """Lovskift i gruppens lovfamilie som tekst til trin 2's input (tom for grupper uden familie)."""
    if g.get("type") != "familie":
        return ""
    return "\n".join(f"{s.dato}: {s.tekst}" for s in lovhistorik.lovskift(g.get("key")))


HASH_VERSION = 2  # 1: udsagns-id'er + lovskift; 2: også udsagnenes indhold


def _input_hash(g: dict[str, Any]) -> str:
    """Hash over udsagnenes id'er OG indhold samt lovskift, så opdaterede trin 1-analyser også udløser ny trin 2-kørsel."""
    import json

    items = [
        {k: u.get(k) for k in ("id", "dato", "udfald", "spoergsmaal", "svar", "type", "praksisudsagn",
                               "vaegt", "citat_verificeret", "afgoerende_fakta", "praksisaendring")}
        for u in sorted(g["udsagn"], key=lambda x: x["id"])
    ]
    return hashlib.sha1((json.dumps(items, ensure_ascii=False, sort_keys=True, default=str) + "|" + _lovskift_tekst(g))
                        .encode("utf-8")).hexdigest()[:16]


def _input_hash_v1(g: dict[str, Any]) -> str:
    """Den ældre hash (kun id'er + lovskift). Grupper, der er syntetiseret med den, regnes stadig for gyldige, så
    skiftet til indholdshash ikke i sig selv udløser en ny (betalt) kørsel af alle grupper."""
    return hashlib.sha1(("|".join(sorted(u["id"] for u in g["udsagn"])) + "|" + _lovskift_tekst(g))
                        .encode()).hexdigest()[:16]


def tidsfelter(linje: dict[str, Any], g: dict[str, Any]) -> dict[str, Any]:
    """Deterministiske tidsfelter for en praksislinje: periode, senest bekræftet (nyeste ledende/støttende udsagn) og
    lovskift i familien efter den seneste bekræftelse (praksis kan være overhalet af lovændring)."""
    dato = {u["id"]: str(u.get("dato") or "")[:10] or None for u in g["udsagn"]}
    alle = sorted(d for i in (*linje["ledende"], *linje["stoettende"], *linje["afvigende"]) if (d := dato.get(i)))
    bekr = sorted(d for i in (*linje["ledende"], *linje["stoettende"]) if (d := dato.get(i)))
    senest = bekr[-1] if bekr else None
    efter = [x for x in lovhistorik.skift_for_gruppe(g.get("type"), g.get("key")) if senest and x.dato > senest]
    return {"periode_fra": alle[0] if alle else None, "periode_til": alle[-1] if alle else None,
            "senest_bekraeftet": senest, "lovskift_efter": [f"{x.dato}: {x.tekst}" for x in efter]}


def gruppe_fil(gid: str):
    return llm.llm_dir("praksislinjer", f"{gid}.json")


def laes_praksislinjer(kun_ok: bool = True) -> list[dict[str, Any]]:
    d = llm.llm_dir("praksislinjer")
    out = []
    for f in sorted(d.glob("*.json")) if d.exists() else []:
        r = llm.laes_json(f)
        if r and (not kun_ok or r.get("status") == "ok"):
            out.append(r)
    return out


_INLINE_RS_REF = re.compile(r"\[([0-9a-f]{8}-[0-9a-f-]{25,29}#rs\d+)\]", re.I)


def _reparer_id(ref: str, tilladte: set[str]) -> str:
    """Ret entydig UUID-slåfejl (fx manglende bindestreg eller 1-2 tegns drift) hvis præcis ét input-id matcher."""
    if ref in tilladte or "#" not in ref:
        return ref
    uuid_del, rs = ref.split("#", 1)
    if len(uuid_del) < 20:  # ret aldrig korte/forkortede id'er
        return ref
    pre = uuid_del[:8].lower()
    kand = [t for t in tilladte if t[:8].lower() == pre and t.endswith("#" + rs)]
    if len(kand) == 1:
        return kand[0]
    if not kand:
        suf = uuid_del[-12:].lower()
        kand = [t for t in tilladte if t.split("#", 1)[0][-12:].lower() == suf and t.endswith("#" + rs)]
        if len(kand) == 1:
            return kand[0]
    if not kand:
        # Eksakt fuld UUID med ét enkelt retsspørgsmål i gruppen (fx #rs1 i stedet for #rs3)
        kand = [t for t in tilladte if t.split("#", 1)[0].lower() == uuid_del.lower()]
        if len(kand) == 1:
            return kand[0]
    return ref


def _reparer_tekst_refs(tekst: str | None, tilladte: set[str]) -> str | None:
    """Ret entydige UUID-slåfejl i inline `[uuid#rsN]`-referencer."""
    if not tekst:
        return tekst
    return _INLINE_RS_REF.sub(lambda m: f"[{_reparer_id(m.group(1), tilladte)}]", tekst)


def valider_id(linjer: Praksislinjer, tilladte: set[str]) -> list[str]:
    """Id'er i output der ikke findes i input (tom liste = OK)."""
    ukendte = []
    for l in linjer.linjer:
        for i in (*l.ledende, *l.stoettende, *l.afvigende):
            if i not in tilladte:
                ukendte.append(i)
    return sorted(set(ukendte))


def aliaser(g: dict[str, Any]) -> dict[str, str]:
    """Korte id'er (U1, U2 …) i kronologisk orden for en gruppes udsagn: udsagns-id -> alias."""
    return {u["id"]: f"U{n}" for n, u in enumerate(prompts.kronologisk(g["udsagn"]), 1)}


_ALIAS_RE = re.compile(r"\b(U\d+)(?:#rs\d+)?\b")  # modellen hænger af og til "#rs1" på aliaset


def fra_alias(d: Any, tilbage: dict[str, str]) -> Any:
    """Oversæt aliaser (U12) tilbage til udsagns-id'er i et parset svar; ukendte efterlades og fanges af valider_id."""
    if isinstance(d, dict):
        return {k: ([_et_alias(str(i), tilbage) for i in v] if k in ("ledende", "stoettende", "afvigende")
                    and isinstance(v, list) else fra_alias(v, tilbage)) for k, v in d.items()}
    if isinstance(d, list):
        return [fra_alias(x, tilbage) for x in d]
    if isinstance(d, str):
        return _ALIAS_RE.sub(lambda m: tilbage.get(m.group(1), m.group(0)), d)
    return d


def _et_alias(i: str, tilbage: dict[str, str]) -> str:
    m = _ALIAS_RE.fullmatch(i.strip("[] "))
    return tilbage.get(m.group(1), i) if m else i


def behandl_svar_trin2(g: dict[str, Any], svar: llm.Svar, *, model: str, prompt_version: str,
                       batch_id: str | None) -> dict[str, Any]:
    rec: dict[str, Any] = {"id": g["id"], "gruppe": {k: g[k] for k in ("navn", "type", "key", "klynge")},
                           "antal_udsagn": len(g["udsagn"]), "input_ids": [u["id"] for u in g["udsagn"]],
                           "input_hash": _input_hash(g), "hash_version": HASH_VERSION, "model": model, "prompt_version": prompt_version,
                           "batch_id": batch_id, "usage": svar.usage, "stop_reason": svar.stop_reason,
                           "oprettet": time.strftime("%Y-%m-%dT%H:%M:%S")}
    if not svar.ok:
        rec.update(status="fejl", fejltype=svar.fejltype, fejl=svar.detalje)
        return rec
    rec["svar_tekst"] = svar.tekst
    try:
        tilbage = {a: i for i, a in aliaser(g).items()}
        pl = Praksislinjer.model_validate(fra_alias(json.loads(svar.tekst), tilbage))
    except (ValidationError, ValueError) as e:
        rec.update(status="fejl", fejltype="skema", fejl=str(e)[:1500])
        return rec
    tilladte = set(rec["input_ids"])
    for l in pl.linjer:
        l.ledende = [_reparer_id(i, tilladte) for i in l.ledende]
        l.stoettende = [_reparer_id(i, tilladte) for i in l.stoettende]
        l.afvigende = [_reparer_id(i, tilladte) for i in l.afvigende]
    ukendte = valider_id(pl, tilladte)
    if ukendte:
        rec.update(status="fejl", fejltype="ugyldige_id", fejl="id'er der ikke findes i input: " + ", ".join(ukendte[:20]))
        return rec
    linjer = []
    for n, l in enumerate(pl.linjer, 1):
        d = l.model_dump()
        d["gaeldende_praksis"] = _reparer_tekst_refs(d["gaeldende_praksis"], tilladte)
        d["udvikling"] = _reparer_tekst_refs(d.get("udvikling"), tilladte)
        brugt: set[str] = set()
        for k in ("ledende", "stoettende", "afvigende"):  # et id kun på én liste (første vinder)
            d[k] = [i for i in dict.fromkeys(d[k]) if i not in brugt]
            brugt.update(d[k])
        d["id"] = f"{g['id']}-{n}"
        d.update(tidsfelter(d, g))
        linjer.append(d)
    rec.update(status="ok", linjer=linjer)
    return rec


def praksislinjer(min_udsagn: int = 3, model: str | None = None, mode: str = "batch", yes: bool = False, client=None,
                  resume: str | None = None, force: bool = False, lokalt: bool | None = None,
                  max_tokens: int | None = None, embed_fn=None, analyser: dict[str, dict[str, Any]] | None = None,
                  sleep: Callable[[float], None] = time.sleep, maks_ventetid: float | None = None,
                  out: Callable[[str], None] = print) -> dict[str, Any]:
    """Trin 2 over de gemte analyser (data/llm/analyse). Uden yes=True: print estimat og stop."""
    model = model or config.PRAKSIS_MODEL
    max_tokens = max_tokens or config.PRAKSISLINJER_MAX_TOKENS
    llm.pris_for(model)
    an = analyser if analyser is not None else laes_analyser()
    # stabil inddeling: byg videre på de gemte resultaters grupper/klynger (ikke ved --force)
    grupper = byg_grupper(an, min_udsagn, embed_fn, anker=None if force else eksisterende_anker())
    by_id = {g["id"]: g for g in grupper}
    out(f"{len(an)} analyser → {len(grupper)} grupper/klynger (≥ {min_udsagn} udsagn).")

    if resume:
        rec = llm.hent_batch_rec(resume)
        if not rec:
            raise ValueError(f"Batch {resume} findes ikke i {llm.batches_fil()}")
        client = client or llm.make_client()
        llm.vent_paa_batch(client, resume, sleep=sleep, maks_ventetid=maks_ventetid, out=out)
        return _saml_trin2(client, [resume], by_id, rec["model"], rec["prompt_version"], out, aktive_ids=set(by_id))

    todo = [g for g in grupper if force or not _gyldig_gruppe(llm.laes_json(gruppe_fil(g["id"])), g, model)]
    out(f"{len(grupper) - len(todo)} grupper har allerede gyldigt resultat; {len(todo)} skal køres.")
    if not todo:
        return {"grupper": len(grupper), "koert": 0, "fejl": {}}
    sys_ = prompts.system_blokke(prompts.SYSTEM_TRIN2)
    fmt = output_format(Praksislinjer)
    reqs = {g["id"]: llm.byg_request(model, sys_, prompts.bygg_bruger_trin2(g["navn"], g["udsagn"], _lovskift_tekst(g), aliaser(g)), fmt,
                                     EFFORT_TRIN2, max_tokens) for g in todo}
    batch = mode == "batch"
    est_client = client
    if est_client is None and lokalt is not True and llm.har_api_adgang():
        est_client = llm.make_client()
    est = llm.estimer("trin 2 (praksislinjer)", model, list(reqs.values()), config.OUTPUT_TOKENS_PR_PRAKSISGRUPPE,
                      batch, client=est_client, lokalt=lokalt)
    out(est.tekst())
    if not yes:
        out("Intet kørt. Tilføj --yes for at starte kørslen.")
        return {"grupper": len(grupper), "estimat": est.dict(), "afventer_bekraeftelse": True}
    arkiver_foraeldede(grupper, out)
    client = client or est_client or llm.make_client()
    if not batch:
        import anthropic

        recs = []
        for n, (gid, p) in enumerate(reqs.items(), 1):
            try:
                svar = llm.laes_besked(llm.kald_direkte(client, p))
            except anthropic.APIError as e:
                svar = llm.Svar(False, "api_fejl", f"{type(e).__name__}: {str(e)[:300]}")
            recs.append(_gem_trin2(by_id[gid], svar, model, PROMPT_VERSION_TRIN2, None))
            out(f"  [{n}/{len(reqs)}] {by_id[gid]['navn']}: {recs[-1]['status']}")
        return _afslut_trin2(recs, [], out, aktive_ids=set(by_id))
    bids = llm.opret_batches(client, reqs, trin="praksislinjer", model=model, prompt_version=PROMPT_VERSION_TRIN2)
    out(f"Batches oprettet: {', '.join(bids)} (genoptag med --resume <id>)")
    for b in bids:
        llm.vent_paa_batch(client, b, sleep=sleep, maks_ventetid=maks_ventetid, out=out)
    return _saml_trin2(client, bids, {g["id"]: g for g in todo}, model, PROMPT_VERSION_TRIN2, out, aktive_ids=set(by_id))


def arkiver_foraeldede(grupper: list[dict[str, Any]], out=print) -> list[str]:
    """Flyt resultater for grupper, der ikke længere findes (fx omnummererede klynger efter ændret gruppering), til
    data/llm/arkiv/praksislinjer-foraeldet, så load-praksis ikke indlæser dem side om side med de nye."""
    d = llm.llm_dir("praksislinjer")
    ids = {g["id"] for g in grupper}
    flyttet = []
    for f in sorted(d.glob("*.json")) if d.exists() else []:
        if f.stem not in ids:
            mal = d.parent / "arkiv" / "praksislinjer-foraeldet" / f.name
            mal.parent.mkdir(parents=True, exist_ok=True)
            f.replace(mal)
            flyttet.append(f.stem)
    if flyttet:
        out(f"{len(flyttet)} resultater for grupper, der ikke længere findes, er flyttet til {mal.parent}.")
    return flyttet


def _gyldig_gruppe(rec, g, model) -> bool:
    if not er_gyldig(rec, model, PROMPT_VERSION_TRIN2):
        return False
    if rec.get("hash_version") == HASH_VERSION:
        return rec.get("input_hash") == _input_hash(g)
    return rec.get("input_hash") in (_input_hash(g), _input_hash_v1(g))


def _gem_trin2(g, svar, model, version, batch_id) -> dict[str, Any]:
    rec = behandl_svar_trin2(g, svar, model=model, prompt_version=version, batch_id=batch_id)
    llm.skriv_json(gruppe_fil(g["id"]), rec)
    return rec


def _ryd_foraeldede_gruppefiler(aktive_ids: set[str]) -> int:
    """Slet gamle gruppe-JSON-filer fra data/llm/praksislinjer/, som ikke længere svarer til en aktiv klynge/gruppe."""
    d = llm.llm_dir("praksislinjer")
    if not d.exists():
        return 0
    ryddet = 0
    for f in d.glob("*.json"):
        if f.stem not in aktive_ids:
            f.unlink(missing_ok=True)
            ryddet += 1
    return ryddet


def _afslut_trin2(recs, mangler, out, aktive_ids: set[str] | None = None) -> dict[str, Any]:
    fejl = {r["id"]: {"type": r.get("fejltype"), "detalje": r.get("fejl")} for r in recs if r["status"] == "fejl"}
    fejl.update({i: {"type": "intet_resultat", "detalje": None} for i in mangler})
    ok = [r for r in recs if r["status"] == "ok"]
    n_linjer = sum(len(r["linjer"]) for r in ok)
    ryddet = _ryd_foraeldede_gruppefiler(aktive_ids) if (aktive_ids and not fejl) else 0
    out(f"Færdig: {len(ok)} grupper → {n_linjer} praksislinjer gemt, {len(fejl)} fejl"
        + (f", {ryddet} forældede gruppefiler fjernet" if ryddet else "")
        + (" (kør igen for at genkøre fejl)." if fejl else "."))
    return {"koert": len(ok), "praksislinjer": n_linjer, "ryddet": ryddet, "fejl": fejl}


def _saml_trin2(client, batch_ids, by_id, model, version, out, aktive_ids: set[str] | None = None) -> dict[str, Any]:
    recs, set_ = [], set()
    sendt = {i for b in batch_ids for i in ((llm.hent_batch_rec(b) or {}).get("custom_ids") or by_id)}
    for b in batch_ids:
        for cid, svar in llm.hent_resultater(client, b).items():
            g = by_id.get(cid)
            if g is None:
                log.warning("resultat for ukendt gruppe %s ignoreret", cid)
                continue
            set_.add(cid)
            recs.append(_gem_trin2(g, svar, model, version, b))
        llm.gem_batch(b, behandlet=True)
    # kun grupper, der var med i batchen, kan mangle (ved --resume indeholder by_id alle grupper)
    return _afslut_trin2(recs, [i for i in by_id if i in sendt and i not in set_], out, aktive_ids=aktive_ids)
