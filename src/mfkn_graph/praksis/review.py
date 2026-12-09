"""Selvstændigt HTML-gennemgangsark (ingen eksterne afhængigheder) til fagperson: pilotafgørelser med udtrukne
retsspørgsmål, citater (grøn/rød efter verifikation) og vurderingsfelter. Knappen 'Eksportér vurderinger' downloader
JSON. Vurderinger gemmes løbende i browserens localStorage."""
from __future__ import annotations

import json
from html import escape as e
from pathlib import Path
from typing import Any

from . import llm, run

CSS = """
body{font:15px/1.5 system-ui,Segoe UI,Arial,sans-serif;max-width:60rem;margin:1.5rem auto;padding:0 1rem;color:#1a1a1a}
h1{font-size:1.4rem} h2{font-size:1.1rem;margin:0} .afg{border:1px solid #bbb;border-radius:6px;margin:1.5rem 0;padding:1rem}
.meta{color:#555;font-size:.9rem} .rs{border-top:1px solid #ddd;margin-top:1rem;padding-top:.8rem}
.tag{display:inline-block;background:#eef;border-radius:3px;padding:0 .4rem;margin-right:.3rem;font-size:.8rem}
.tag.central{background:#dfe9ff;font-weight:600} blockquote{margin:.5rem 0;padding:.4rem .8rem;border-left:4px solid}
blockquote.ok{border-color:#2e8b3d;background:#eef8ef} blockquote.fejl{border-color:#c0392b;background:#fdeeed}
.vur{background:#fafafa;padding:.5rem;margin-top:.5rem} .vur label{margin-right:1rem} textarea{width:100%;height:3.2rem}
.top{position:sticky;top:0;background:#fff;padding:.5rem 0;border-bottom:1px solid #ccc} button{padding:.4rem .9rem}
.fejl-tekst{color:#c0392b;font-size:.85rem} dl{margin:.3rem 0} dt{font-weight:600;display:inline} dd{display:inline;margin:0}
dd::after{content:"";display:block}
"""

JS = """
const KEY=__KEY__;
let state=JSON.parse(localStorage.getItem(KEY)||'{}');
function save(){localStorage.setItem(KEY,JSON.stringify(state));upd();}
function upd(){const n=document.querySelectorAll('.vur').length;
 const d=Object.values(state).filter(x=>x.vurdering).length;document.getElementById('taeller').textContent=d+' / '+n+' vurderet';}
document.querySelectorAll('.vur').forEach(v=>{const id=v.dataset.id;const s=state[id]||{};
 v.querySelectorAll('input[type=radio]').forEach(r=>{if(s.vurdering===r.value)r.checked=true;
  r.addEventListener('change',()=>{state[id]=Object.assign(state[id]||{},{vurdering:r.value});save();});});
 const t=v.querySelector('textarea');t.value=s.kommentar||'';
 t.addEventListener('input',()=>{state[id]=Object.assign(state[id]||{},{kommentar:t.value});save();});});
document.getElementById('eksport').addEventListener('click',()=>{
 const out=[...document.querySelectorAll('.vur')].map(v=>({id:v.dataset.id,afgoerelse:v.dataset.afg,jnr:v.dataset.jnr,
  vurdering:(state[v.dataset.id]||{}).vurdering||null,kommentar:(state[v.dataset.id]||{}).kommentar||''}));
 const b=new Blob([JSON.stringify(out,null,2)],{type:'application/json'});const a=document.createElement('a');
 a.href=URL.createObjectURL(b);a.download='vurderinger.json';a.click();});
upd();
"""


def _vurdering(id_: str, afg: str, jnr: str) -> str:
    radios = "".join(f'<label><input type="radio" name="v-{e(id_)}" value="{v}"> {t}</label>'
                     for v, t in (("korrekt", "Korrekt"), ("delvist", "Delvist korrekt"), ("forkert", "Forkert")))
    return (f'<div class="vur" data-id="{e(id_)}" data-afg="{e(afg)}" data-jnr="{e(jnr)}">{radios}'
            f'<textarea placeholder="Kommentar (hvad er forkert eller mangler?)"></textarea></div>')


def _afg_html(r: dict[str, Any]) -> str:
    m = r.get("afgoerelse") or {}
    a = r["analyse"]
    jnr = ", ".join(m.get("jnr") or [])
    h = [f'<section class="afg" id="a-{e(r["id"])}">',
         f'<h2><a href="{e(m.get("url") or "#")}" target="_blank" rel="noopener">{e(m.get("titel") or r["id"])}</a></h2>',
         f'<div class="meta">{e(jnr)} · {e(str(m.get("dato") or ""))} · udfald: {e(", ".join(m.get("udfald") or []) or "—")}'
         f' · {e(", ".join(m.get("lovomraader") or []))}'
         f'{" · <b>hele teksten sendt (ingen vurderingssektion)</b>" if r.get("fuld_tekst") else ""}</div>',
         f'<p><b>Resumé:</b> {e(a["resume"])}</p>',
         *([f'<div class="meta">Udfald ifølge analysen: <b>{e(a["udfald"])}</b></div>'] if a.get("udfald") else []),
         f'<div class="meta">Projekttype: {e(a["projekttype"])} · Klagertyper: {e(", ".join(a["klagertyper"]))}'
         f' · Praksisændring: {"ja – " + e(a["praksisaendring"]["begrundelse"] or "") if a["praksisaendring"]["aendres"] else "nej"}'
         '</div>']
    for n, (rs, v) in enumerate(zip(a["retsspoergsmaal"], r["verifikation"]), 1):
        rid = f'{r["id"]}#rs{n}'
        best = ", ".join(e(b.get("raw") or b.get("key") or "?") + (f' → <code>{e(b["key"])}</code>' if b.get("key") else " (ikke normaliseret)")
                         + ("" if b.get("i_graf") in (True, None) else " (findes ikke i grafen)") for b in v["bestemmelser"]) or "—"
        ok = v["citat_verificeret"]
        h.append(
            f'<div class="rs"><span class="tag {e(rs["vaegt"])}">{e(rs["vaegt"])}</span><span class="tag">{e(rs["type"])}</span>'
            f'<b>{e(rs["spoergsmaal"])}</b>'
            f'<dl><dt>Svar: </dt><dd>{e(rs["svar"])}</dd><dt>Praksisudsagn: </dt><dd>{e(rs["praksisudsagn"])}</dd>'
            f'<dt>Afgørende fakta: </dt><dd>{e("; ".join(rs["afgoerende_fakta"]) or "—")}</dd>'
            f'<dt>Bestemmelser: </dt><dd>{best}</dd>'
            f'<dt>Henviser til: </dt><dd>{e("; ".join(rs["henviser_til"]) or "—")}</dd></dl>'
            f'<blockquote class="{"ok" if ok else "fejl"}">{e(rs["citat"])}'
            f'<div class="{"meta" if ok else "fejl-tekst"}">{"Citat verificeret i teksten" + (" (med udeladelser)" if v.get("citat_metode") == "med_udeladelser" else "") if ok else "Citat IKKE fundet i teksten: " + e(v.get("citat_aarsag") or "")}'
            f'{" · over 500 tegn" if v.get("citat_for_langt") else ""}</div></blockquote>'
            + _vurdering(rid, r["id"], jnr) + '</div>')
    if not a["retsspoergsmaal"]:
        h.append('<p class="meta">Ingen retsspørgsmål udtrukket.</p>')
    h.append("</section>")
    return "\n".join(h)


def gennemgang(ids: list[str] | None = None, ud: str | Path | None = None,
               analyser: dict[str, dict[str, Any]] | None = None) -> Path:
    """Skriv gennemgangsarket (default data/llm/gennemgang.html) for `ids` (default: alle gyldige analyser)."""
    an = run.laes_analyser() if analyser is None else analyser
    valgt = [an[i] for i in (ids or sorted(an, key=lambda i: (an[i].get("afgoerelse") or {}).get("dato") or ""))
             if i in an]
    q = run.kvalitet(valgt) if valgt else {"retsspoergsmaal": 0, "andel_citater_verificeret": 0, "andel_med_central": 0,
                                           "andel_bestemmelser_i_graf": 0}
    vers = sorted({str(r.get("prompt_version") or "v1") for r in valgt}) or ["v1"]
    ls_key = "mfkn-gennemgang-" + "-".join(vers)
    js = JS.replace("__KEY__", json.dumps(ls_key))
    body = "\n".join(_afg_html(r) for r in valgt)
    html = f"""<!doctype html><html lang="da"><head><meta charset="utf-8"><title>Gennemgang af praksisanalyser</title>
<style>{CSS}</style></head><body>
<div class="top"><h1>Gennemgang af praksisanalyser</h1>
<div class="meta">{len(valgt)} afgørelser · {q['retsspoergsmaal']} retsspørgsmål · verificerede citater
{q['andel_citater_verificeret']:.0%} · afgørelser med ≥1 central {q['andel_med_central']:.0%}
 · <span id="taeller"></span> <button id="eksport">Eksportér vurderinger</button></div></div>
<p class="meta">Vurdér for hvert retsspørgsmål, om det er korrekt udtrukket (spørgsmål, praksisudsagn, vægt, bestemmelser)
og om citatet understøtter udsagnet. Grøn kant = citatet findes ordret i afgørelsen; rød = det gør det ikke.
Åbn afgørelsen via titlen for at kontrollere. Vurderinger gemmes i browseren, indtil du eksporterer dem.</p>
{body}
<script>{js}</script></body></html>"""
    p = Path(ud) if ud else llm.llm_dir("gennemgang.html")
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(html, encoding="utf-8")
    return p
