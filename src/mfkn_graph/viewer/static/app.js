/* MFKN-praksis: statisk viewer. Data kommer fra data/*.js (se viewer/eksport.py), så siden virker uden server. */
"use strict";

// ------------------------------------------------------------------ data
const MFKN = (() => {
  const ventende = {};
  const cache = {};
  let klar;
  const indeksKlar = new Promise(r => (klar = r));
  function data(navn, d) {
    cache[navn] = d;
    if (navn === "indeks") klar(d);
    if (ventende[navn]) { ventende[navn].forEach(f => f(d)); delete ventende[navn]; }
  }
  function hent(navn) {
    if (cache[navn]) return Promise.resolve(cache[navn]);
    return new Promise((ok, fejl) => {
      const foerste = !ventende[navn];
      (ventende[navn] = ventende[navn] || []).push(ok);
      if (!foerste) return;
      const s = document.createElement("script");
      s.src = `data/${navn}.js`;
      s.onerror = () => fejl(new Error(`Kunne ikke hente data/${navn}.js`));
      document.head.appendChild(s);
    });
  }
  return { data, hent, indeksKlar };
})();
window.MFKN = MFKN;

let IX; // indekset
const pad2 = n => String(n).padStart(2, "0");
const afg = i => {
  const r = IX.afg[i];
  return { i, id: r[0], jnr: r[1], dato: r[2], titel: r[3], udfald: r[4].map(u => IX.udfald[u]),
           lovomr: r[5].map(u => IX.lovomraader[u]), niveau: r[6], score: r[7], spand: r[8] };
};
const pl = i => {
  const r = IX.pl[i];
  return { i, id: r[0], titel: r[1], styrke: r[2], fra: r[3], til: r[4], akt: r[5], antal: r[6], adv: r[7],
           dublet: r[8], spand: r[9], uddrag: r[10] };
};
const best = i => { const r = IX.best[i]; return { i, key: r[0], label: r[1], nAfg: r[2], nPl: r[3], spand: r[4] }; };
const ekstern = e => { const r = IX.ekstern[e]; return { key: r[0], tekst: r[1], dato: r[2], udsteder: r[3], niveau: r[4],
                                                         score: r[5], antal: r[6] }; };
const afgDetalje = i => MFKN.hent(`a/${pad2(afg(i).spand)}`).then(d => d[i] || {});
const plDetalje = i => MFKN.hent(`p/${pad2(pl(i).spand)}`).then(d => d[i] || {});
const bestDetalje = i => MFKN.hent(`b/${pad2(best(i).spand)}`).then(d => d[i] || {});
// nævnets begrundelse: data/t/NN.js er base64(gzip(json)) for hele spandet; pakkes ud én gang pr. spand
const _tSpand = new Map();
async function begrundelse(i) {
  const sp = afg(i).spand;
  if (!_tSpand.has(sp)) _tSpand.set(sp, MFKN.hent(`t/${pad2(sp)}`).then(async b64 => {
    if (typeof b64 !== "string" || !b64 || typeof DecompressionStream === "undefined") return {};
    const bytes = Uint8Array.from(atob(b64), c => c.charCodeAt(0));
    return JSON.parse(await new Response(new Blob([bytes]).stream().pipeThrough(new DecompressionStream("gzip"))).text());
  }));
  const r = (await _tSpand.get(sp))[i];
  return r ? { tekst: r[0], kunVurdering: !!r[1] } : null;
}
function begrundelseVisning(tekst) {
  return tekst.split("\n\n").flatMap(blok => {
    const linjer = blok.split("\n");
    const h = linjer[0].startsWith("## ") ? el("h3", {}, linjer.shift().slice(3)) : null;
    return [h, ...linjer.filter(Boolean).map(l => el("p", {}, l))];
  });
}
let afgIdx, plIdx, bestIdx;

// ------------------------------------------------------------------ DOM-hjælpere (tekst sættes altid med textContent)
function el(tag, attrs, ...born) {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v == null || v === false) continue;
    if (k === "class") e.className = v;
    else if (k.startsWith("on")) e.addEventListener(k.slice(2), v);
    else e.setAttribute(k, v === true ? "" : v);
  }
  for (const b of born.flat(Infinity)) if (b != null && b !== false) e.append(b instanceof Node ? b : String(b));
  return e;
}
const SVGNS = "http://www.w3.org/2000/svg";
function sv(tag, attrs, ...born) {
  const e = document.createElementNS(SVGNS, tag);
  for (const [k, v] of Object.entries(attrs || {})) if (v != null) e.setAttribute(k, v);
  for (const b of born.flat(Infinity)) if (b != null) e.append(b instanceof Node ? b : document.createTextNode(String(b)));
  return e;
}
const fyld = (node, ...born) => node.replaceChildren(...born.flat(Infinity).filter(b => b != null && b !== false));
const kort = (...born) => el("div", { class: "kort" }, ...born);
const fmtDato = d => {
  if (!d) return "";
  const [y, m, dd] = d.split("-");
  return `${+dd}.${+m}.${y}`;
};
const tal = n => n.toLocaleString("da-DK");
const STYRKE = ["Fast praksis", "Begyndende praksis", "Uklar/modstridende", "Enkeltstående"];
const AKT = ["Gældende", "Usikker", "Forladt"];
const NIVEAU = ["Principiel", "Sandsynligt principiel", "Muligt principiel"];
const KAT = ["Brugt som praksis", "Partens henvisning", "Uklar sammenhæng", "Samme sagsforløb"];
const ROLLE = ["Ledende", "Støttende", "Afvigende"];
const RS_TYPE = { materiel_fortolkning: "materiel fortolkning", skoen: "skøn", proces: "proces", formalitet: "formalitet",
                  bevis_oplysning: "bevis/oplysning", eu_ret: "EU-ret" };

const afgLink = i => { const a = afg(i); return el("a", { href: `#/afg/${a.id}` }, a.jnr || "(uden jnr)"); };
const plLink = i => el("a", { href: `#/pl/${pl(i).id}` }, pl(i).titel);
const bestLink = i => el("a", { href: `#/best/${encodeURIComponent(best(i).key)}` }, best(i).label);
const niveauChip = n => n >= 0 ? el("span", { class: `chip niv-${n}` }, NIVEAU[n]) : null;

function statusIkon(type) { // advarsel/kritisk: ikon + label, aldrig farve alene
  const farve = type === "kritisk" ? "var(--critical)" : "var(--warning)";
  const s = sv("svg", { width: 14, height: 14, viewBox: "0 0 16 16", "aria-hidden": "true" },
    sv("path", { d: "M8 1.5 15 14.5H1z", fill: farve }),
    sv("rect", { x: 7.2, y: 6, width: 1.6, height: 4.5, fill: "#0b0b0b" }),
    sv("rect", { x: 7.2, y: 11.5, width: 1.6, height: 1.6, fill: "#0b0b0b" }));
  return s;
}
function aktChip(a) {
  if (a === 1) return el("span", { class: "chip status" }, statusIkon("advarsel"), "Aktualitet usikker");
  if (a === 2) return el("span", { class: "chip status" }, statusIkon("kritisk"), "Forladt praksis");
  if (a === 0) return el("span", { class: "chip" }, "Gældende");
  return null;
}

// ------------------------------------------------------------------ tooltip
const tip = document.getElementById("tip");
function visTip(evt, ...born) {
  tip.replaceChildren(...born.flat());
  tip.hidden = false;
  let x, y;
  if (evt.clientX != null && evt.type !== "focus") { x = evt.clientX; y = evt.clientY; }
  else { const r = evt.target.getBoundingClientRect(); x = r.left + r.width / 2; y = r.top; }
  const w = tip.offsetWidth, h = tip.offsetHeight;
  tip.style.left = Math.max(8, Math.min(window.innerWidth - w - 8, x + 14)) + "px";
  tip.style.top = (y + h + 24 > window.innerHeight ? y - h - 12 : y + 16) + "px";
}
const skjulTip = () => { tip.hidden = true; };
function interaktiv(g, tipFn, href) {
  g.setAttribute("class", (g.getAttribute("class") || "") + " mark");
  g.setAttribute("tabindex", "0");
  if (href) g.setAttribute("role", "link");
  const vis = e => visTip(e, tipFn());
  g.addEventListener("pointermove", vis);
  g.addEventListener("focus", vis);
  g.addEventListener("pointerleave", skjulTip);
  g.addEventListener("blur", skjulTip);
  if (href) {
    g.addEventListener("click", () => { skjulTip(); location.hash = href; });
    g.addEventListener("keydown", e => { if (e.key === "Enter") { skjulTip(); location.hash = href; } });
  }
  return g;
}

// ------------------------------------------------------------------ tidsakse
const aarFra = d => { const [y, m, dd] = d.split("-").map(Number); return y + (m - 1) / 12 + (dd - 1) / 365; };
function tidsskala(datoer, x0, x1) {
  let lo = Math.min(...datoer.map(aarFra)), hi = Math.max(...datoer.map(aarFra));
  if (hi - lo < 2) { const m = (lo + hi) / 2; lo = m - 1; hi = m + 1; }
  lo = Math.floor(lo); hi = Math.ceil(hi + 0.01);
  const f = d => x0 + (aarFra(d) - lo) / (hi - lo) * (x1 - x0);
  f.lo = lo; f.hi = hi; f.fraAar = a => x0 + (a - lo) / (hi - lo) * (x1 - x0);
  return f;
}
function aarAkse(svg, skala, y, top) {
  const span = skala.hi - skala.lo, trin = span > 24 ? 5 : span > 10 ? 2 : 1;
  for (let a = Math.ceil(skala.lo / trin) * trin; a <= skala.hi; a += trin) {
    const x = skala.fraAar(a);
    svg.append(sv("line", { class: "gitterlinje", x1: x, x2: x, y1: top, y2: y }));
    svg.append(sv("text", { x, y: y + 15, "text-anchor": "middle", class: "tal" }, a));
  }
  svg.append(sv("line", { class: "akse", x1: skala.fraAar(skala.lo), x2: skala.fraAar(skala.hi), y1: y, y2: y }));
}
function lovskiftLinjer(svg, skala, lovskift, top, bund) {
  const synlige = lovskift.filter(([d]) => aarFra(d) > skala.lo && aarFra(d) < skala.hi);
  synlige.forEach(([d, tekst], n) => {
    const x = skala(d);
    const g = sv("g", {});
    g.append(sv("line", { class: "lovskift", x1: x, x2: x, y1: top + 9, y2: bund }));
    g.append(sv("circle", { class: "lovskift-nr", cx: x, cy: top, r: 8 }));
    g.append(sv("text", { class: "lovskift-tekst", x, y: top + 3.5, "text-anchor": "middle" }, n + 1));
    g.append(sv("rect", { class: "hit", x: x - 10, y: top - 10, width: 20, height: bund - top + 10 }));
    svg.append(interaktiv(g, () => [el("div", { class: "v" }, `Lovskift ${n + 1} · ${fmtDato(d)}`), el("div", {}, tekst)]));
  });
  return synlige;
}
function lovskiftListe(synlige) {
  if (!synlige.length) return null;
  return el("ol", { class: "meta", style: "margin:.4rem 0 0;padding-left:1.3rem" },
    synlige.map(([d, t]) => el("li", {}, el("span", { class: "tal" }, fmtDato(d)), " – ", t)));
}
// stabl prikker, der ville overlappe, i højst `maks` rækker (væk fra midten); er de fulde, flyttes prikken lidt til
// højre (datoen står i tooltip'en). Returnerer antal brugte rækker.
function stabl(punkter, afstand, maks = 6) {
  const raekker = [];
  let brugt = 0;
  for (const p of punkter.sort((a, b) => a.x - b.x)) {
    let x = p.x;
    for (;;) {
      const r = [...Array(maks).keys()].find(k => (raekker[k] ?? -Infinity) <= x - afstand);
      if (r != null) { raekker[r] = x; p.raekke = r; p.x = x; brugt = Math.max(brugt, r + 1); break; }
      x = Math.min(...raekker.slice(0, maks)) + afstand;
    }
  }
  return brugt;
}
const bredde = el => Math.max(320, Math.min(el.clientWidth || 800, 1100));

// ------------------------------------------------------------------ søgning
const FORK = { mbl: "miljøbeskyttelsesloven", nbl: "naturbeskyttelsesloven", mvl: "miljøvurderingsloven",
  hbl: "husdyrbrugloven", jfl: "jordforureningsloven", vfl: "vandforsyningsloven", vll: "vandløbsloven",
  pl: "planloven", rsl: "råstofloven", kbl: "kystbeskyttelsesloven", fvl: "forvaltningsloven",
  vvm: "miljøvurderingsloven", "vvm-loven": "miljøvurderingsloven" };
const norm = s => (s || "").toLowerCase().replace(/§\s*/g, "§ ").replace(/\s+/g, " ").trim();
function tokens(q) {
  return norm(q).split(" ").filter(Boolean).map(t => FORK[t] || t).map(t => /\d/.test(t)
    ? new RegExp(`(^|[^0-9a-zæøå])${t.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")}(?![0-9])`) : t);
}
const har = (s, t) => typeof t === "string" ? s.includes(t) : t.test(s);
let HAY;
function hoestak() {
  if (HAY) return HAY;
  HAY = {
    afg: IX.afg.map(r => norm(`${r[1]} ${r[3]}`)),
    pl: IX.pl.map(r => norm(`${r[1]} ${r[10]}`)),
    best: IX.best.map(r => norm(`${r[0]} ${r[1]}`)),
  };
  return HAY;
}
function soeg(q, maks = 30) {
  const t = tokens(q);
  if (!t.length) return { afg: [], pl: [], best: [] };
  const h = hoestak();
  const match = (liste, score) => {
    const ud = [];
    liste.forEach((s, i) => { if (t.every(x => har(s, x))) ud.push([score(i, s), i]); });
    ud.sort((a, b) => b[0] - a[0] || a[1] - b[1]);
    return { antal: ud.length, ids: ud.slice(0, maks).map(x => x[1]) };
  };
  const qn = norm(q);
  return {
    afg: match(h.afg, (i, s) => (norm(IX.afg[i][1]).includes(qn) ? 100 : 0) + IX.afg[i][7] + (IX.afg[i][2] || "").slice(0, 4) / 1e4),
    pl: match(h.pl, (i, s) => (har(norm(IX.pl[i][1]), t[0]) ? 10 : 0) + (3 - Math.max(0, IX.pl[i][2])) * 2 +
                           Math.log1p(IX.pl[i][6]) - (IX.pl[i][8] >= 0 ? 5 : 0)),
    best: match(h.best, (i, s) => (s.startsWith(qn) ? 100 : 0) + Math.log1p(IX.best[i][2])),
  };
}

// ------------------------------------------------------------------ visninger
const app = document.getElementById("app");
function side(titel, ...born) {
  document.title = titel ? `${titel} · MFKN-praksis` : "MFKN-praksis";
  app.replaceChildren(...born.flat(Infinity).filter(b => b != null && b !== false));
  window.scrollTo(0, 0);
}
function afgRaekke(i, ekstra) {
  const a = afg(i);
  return el("li", {},
    el("div", { class: "meta" }, el("span", { class: "tal" }, fmtDato(a.dato)), " · ", afgLink(i),
      a.udfald.length ? ` · ${a.udfald.join(", ")}` : "", " ", niveauChip(a.niveau)),
    el("div", { class: "titel" }, el("a", { href: `#/afg/${a.id}` }, a.titel)), ekstra);
}
function plRaekke(i, ekstra) {
  const p = pl(i);
  return el("li", {},
    el("div", { class: "titel" }, plLink(i)),
    el("div", { class: "chips" }, el("span", { class: "chip" }, STYRKE[p.styrke] || "–"),
      el("span", { class: "chip tal" }, `${p.antal} afgørelser`), el("span", { class: "chip tal" }, `${(p.fra || "").slice(0, 4)}–${(p.til || "").slice(0, 4)}`),
      p.akt === 1 || p.adv ? el("span", { class: "chip status" }, statusIkon("advarsel"), p.akt === 1 ? "Aktualitet usikker" : "Se advarsler") : null,
      p.dublet >= 0 ? el("span", { class: "chip" }, "Dublet") : null, ekstra),
    el("div", { class: "uddrag" }, p.uddrag));
}
function flere(alle, raekke, trin = 50) {
  let vist = 0;
  const ul = el("ul", { class: "liste" });
  const knap = el("button", { class: "knap", onclick: () => vis() }, "Vis flere");
  const vis = () => {
    alle.slice(vist, vist + trin).forEach(x => ul.append(raekke(x)));
    vist += trin;
    knap.classList.toggle("skjult", vist >= alle.length);
  };
  vis();
  return [ul, el("div", { style: "margin-top:.6rem" }, knap)];
}

function forside() {
  const principielle = IX.afg.map((r, i) => i).filter(i => IX.afg[i][6] === 0).sort((a, b) => IX.afg[b][7] - IX.afg[a][7]);
  const faste = IX.pl.map((r, i) => i).filter(i => IX.pl[i][2] === 0 && IX.pl[i][8] < 0).sort((a, b) => IX.pl[b][6] - IX.pl[a][6]);
  const tile = (lbl, val, href) => el("a", { class: "tile", href }, el("div", { class: "lbl" }, lbl), el("div", { class: "val" }, tal(val)));
  side("",
    el("h1", {}, "Praksis fra Miljø- og Fødevareklagenævnet og forgængerne"),
    el("p", { class: "meta" }, "Søg på journalnummer, titel, praksislinje eller bestemmelse (fx ", el("a", { href: "#/soeg/mbl § 42" }, "mbl § 42"),
      ", ", el("a", { href: "#/soeg/screening" }, "screening"), ", ", el("a", { href: "#/soeg/støj vindmøller" }, "støj vindmøller"), ")."),
    el("div", { class: "tiles" },
      tile("Afgørelser", IX.afg.length, "#/soeg/"),
      tile("Praksislinjer", IX.pl.length, "#/praksislinjer"),
      tile("Principielle afgørelser", principielle.length, "#/principielle"),
      tile("Bestemmelser", IX.best.length, "#/bestemmelser")),
    el("div", { class: "to-kol" },
      kort(el("h2", {}, "Mest principielle afgørelser"),
        el("p", { class: "meta" }, "Beregnet ud fra, hvor ofte og hvordan senere afgørelser henviser til dem."),
        el("ul", { class: "liste" }, principielle.slice(0, 10).map(i => afgRaekke(i)))),
      kort(el("h2", {}, "Fast praksis med flest afgørelser"),
        el("ul", { class: "liste" }, faste.slice(0, 8).map(i => plRaekke(i))))));
}

function soegeside(q) {
  document.getElementById("soeg").value = q;
  if (!q.trim()) {
    const alle = IX.afg.map((r, i) => i).sort((a, b) => (IX.afg[b][2] || "").localeCompare(IX.afg[a][2] || ""));
    return side("Alle afgørelser", el("h1", {}, "Alle afgørelser"), el("p", { class: "meta" }, `${tal(alle.length)} afgørelser, nyeste først.`),
      kort(flere(alle, afgRaekke)));
  }
  const r = soeg(q, 60);
  const sektion = (titel, res, raekke) => res.antal ? kort(el("h2", {}, `${titel} `, el("span", { class: "meta tal" }, `(${tal(res.antal)})`)),
    el("ul", { class: "liste" }, res.ids.map(raekke)), res.antal > res.ids.length ? el("p", { class: "meta" }, `Viser de ${res.ids.length} bedste. Gør søgningen mere præcis for at se andre.`) : null) : null;
  const ingen = !r.afg.antal && !r.pl.antal && !r.best.antal;
  // brede søgning (ord kan mangle, rangeret efter relevans) i resuméer, retsspørgsmål og praksislinjer:
  // bruges når den præcise søgning giver få hits, eller når søgningen er et helt spørgsmål
  const indholdsord = typeof ordliste === "function" ? ordliste(q) : [];
  const bred = typeof soegeindeks === "function" && indholdsord.length >= 2 && (ingen || r.afg.antal + r.pl.antal < 5 || indholdsord.length >= 4);
  const bredBoks = bred ? el("div", {}, kort(el("p", { class: "meta" }, "Søger bredere i resuméer og praksislinjer …"))) : null;
  const spoergKnap = indholdsord.length >= 3 ? el("p", {}, el("a", { class: "knap", href: "#/spoerg", onclick: () => { if (typeof SP === "object") SP.forudfyld = q; } }, "Spørg Claude om dette"),
    el("span", { class: "meta" }, " – får et samlet svar med henvisninger til praksis")) : null;
  side(`Søgning: ${q}`, el("h1", {}, "Søgning: ", el("span", {}, q)),
    ingen && !bred ? el("p", {}, "Ingen resultater. Prøv færre eller andre ord. Søgningen finder ord i journalnumre, titler, resuméer, praksislinjer og bestemmelser – ikke i hele afgørelsesteksten.") : null,
    ingen && bred ? el("p", { class: "meta" }, "Ingen afgørelser eller praksislinjer indeholder alle ordene. Nedenfor er de bedste match, hvor nogle af ordene kan mangle.") : null,
    spoergKnap,
    sektion("Bestemmelser", { antal: r.best.antal, ids: r.best.ids.slice(0, 8) }, i => el("li", {}, bestLink(i), el("span", { class: "meta tal" }, ` · ${best(i).nAfg} afgørelser · ${best(i).nPl} praksislinjer`))),
    el("div", { class: "to-kol" }, sektion("Praksislinjer", r.pl, i => plRaekke(i)), sektion("Afgørelser", r.afg, i => afgRaekke(i))),
    bredBoks);
  if (bred) {
    const hash = location.hash;
    soegeindeks().then(ix => {
      if (location.hash !== hash || !bredBoks.isConnected) return;
      const vistA = new Set(r.afg.ids), vistP = new Set(r.pl.ids);
      const pls = bm25(ix.pl, q, 15, j => !vistP.has(j)).map(x => x[0]);
      const afgs = bm25(ix.afg, q, 30, i => !vistA.has(i)).map(x => x[0]);
      fyld(bredBoks, !pls.length && !afgs.length ? el("p", {}, "Heller ikke den brede søgning fandt noget. Prøv andre fagord.") :
        [el("h2", {}, ingen ? "Bedste match" : "Flere mulige match"),
         el("p", { class: "meta" }, "Rangeret efter hvor godt resumé, retsspørgsmål og praksislinjer matcher dine ord. Ikke alle ord behøver at indgå."),
         el("div", { class: "to-kol" },
           pls.length ? kort(el("h2", {}, "Praksislinjer"), el("ul", { class: "liste" }, pls.map(j => plRaekke(j)))) : null,
           afgs.length ? kort(el("h2", {}, "Afgørelser"), el("ul", { class: "liste" }, afgs.map(i => afgRaekke(i)))) : null)]);
    }).catch(() => fyld(bredBoks, el("p", { class: "meta" }, "Den brede søgning kunne ikke indlæses.")));
  }
}

// --- afgørelse
async function afgSide(id) {
  const i = afgIdx.get(id);
  if (i == null) return side("Ukendt", el("h1", {}, "Afgørelsen findes ikke i eksporten"));
  const a = afg(i);
  const d = await afgDetalje(i);
  const url = `https://mfkn.naevneneshus.dk/afgoerelse/${a.id}`;
  const net = el("div");
  const lignende = el("div", {}, el("p", { class: "meta" }, "Henter …"));
  const begrBoks = el("div", { class: "begrundelse" });
  const begrKort = kort(el("details", { class: "begr" },
    el("summary", {}, el("h2", { style: "display:inline" }, "Nævnets begrundelse"), el("span", { class: "meta" }, " · vis teksten")),
    begrBoks));
  begrKort.querySelector("details").addEventListener("toggle", function () {
    if (!this.open || begrBoks.dataset.hentet) return;
    begrBoks.dataset.hentet = "1";
    fyld(begrBoks, el("p", { class: "meta" }, "Henter …"));
    begrundelse(i).then(b => fyld(begrBoks, !b ? el("p", { class: "meta" }, "Teksten er ikke med i eksporten.") : [
      el("p", { class: "meta" }, b.kunVurdering ? "Nævnets vurdering og afgørelse, uddraget af afgørelsens tekst. Fodnoter er udeladt." : "Afgørelsen har ingen genkendelige afsnitsoverskrifter, så hele teksten vises. Fodnoter er udeladt.",
        " ", el("a", { href: url, target: "_blank", rel: "noopener" }, "Hele afgørelsen ↗")),
      begrundelseVisning(b.tekst)])).catch(() => fyld(begrBoks, el("p", { class: "meta" }, "Teksten kunne ikke hentes.")));
  });
  const venstre = [
    begrKort,
    kort(el("h2", {}, "Henvisninger"), net),
    d.rs ? kort(el("h2", {}, `Retsspørgsmål (${d.rs.length})`), el("p", { class: "meta" }, "Maskinlavet analyse. Citaterne er kontrolleret mod afgørelsens tekst."),
      d.rs.map((r, n) => el("div", { class: "rs", id: `rs${n + 1}` },
        el("div", { class: "spm" }, r.s),
        el("div", { class: "chips" }, el("span", { class: "chip" }, RS_TYPE[r.t] || r.t), el("span", { class: "chip" }, r.w === "central" ? "Central" : "Sekundær"),
          (r.b || []).map(b => el("a", { class: "chip", href: `#/best/${encodeURIComponent(best(b).key)}` }, best(b).label))),
        el("p", {}, r.sv),
        r.u ? el("p", {}, el("strong", {}, "Praksisudsagn: "), r.u) : null,
        r.c ? el("blockquote", {}, r.c) : null,
        r.c ? el("div", { class: "ok" }, r.v ? "Citatet findes ordret i afgørelsen." : "Citatet kunne ikke genfindes ordret – kontrollér i afgørelsen.") : null))) : null,
  ];
  const fakta = [["Påklaget myndighed", d.myndighed], ["Kommune", d.kommuner], ["Emner", d.emner], ["Lovområde", a.lovomr],
                 ["Projekttype", d.projekttype && [d.projekttype]]].filter(([, v]) => v && v.length);
  const hoejre = [
    d.principiel ? kort(el("h2", {}, "Principiel?"), el("div", { class: "chips" }, niveauChip(a.niveau), el("span", { class: "chip tal" }, `score ${a.score}`)),
      el("ul", { style: "margin:.3rem 0 0;padding-left:1.1rem" }, d.principiel.map(b => el("li", {}, b))),
      el("p", { class: "meta" }, "Beregnet markering ud fra henvisninger fra senere afgørelser – ikke en officiel betegnelse.")) : null,
    d.resume ? kort(el("h2", {}, "Resumé"), el("p", {}, d.resume), d.aendring ? el("p", {}, el("strong", {}, "Praksisændring: "), d.aendring === true ? "ja" : d.aendring) : null) : null,
    fakta.length || d.naevn != null ? kort(el("h2", {}, "Fakta"), el("table", { class: "tabel" }, el("tbody", {},
      fakta.map(([k, v]) => el("tr", {}, el("td", { class: "meta" }, k), el("td", {}, v.join(", ")))),
      d.naevn != null ? el("tr", {}, el("td", { class: "meta" }, "Afgjort af"), el("td", {}, d.naevn ? "Nævnet" : "Formanden/sekretariatet")) : null,
      d.domstol ? el("tr", {}, el("td", { class: "meta" }, "Domstol"), el("td", {}, "Indbragt for domstolene")) : null))) : null,
    d.pl ? kort(el("h2", {}, `Indgår i praksislinjer (${d.pl.length})`), el("ul", { class: "liste" }, d.pl.map(([j, r]) => el("li", {},
      el("div", { class: "meta" }, ROLLE[r] || ""), plLink(j))))) : null,
    kort(el("h2", {}, "Lignende afgørelser"), el("p", { class: "meta" }, "Ligner i indhold (beregnet ud fra teksternes betydning), uanset om sagerne henviser til hinanden."), lignende),
    d.best ? kort(el("h2", {}, "Bestemmelser"), el("p", { class: "meta" }, "Fed: anvendt som hjemmel."),
      el("div", { class: "chips" }, d.best.slice(0, 30).map(([b, hj]) => el("a", { class: "chip", href: `#/best/${encodeURIComponent(best(b).key)}`, style: hj ? "font-weight:600" : null }, best(b).label)))) : null,
  ];
  side(a.jnr || a.titel,
    el("div", { class: "eyebrow tal" }, `${a.jnr} · ${fmtDato(a.dato)}`),
    el("h1", {}, a.titel),
    el("div", { class: "chips" }, a.udfald.map(u => el("span", { class: "chip" }, u)), niveauChip(a.niveau),
      el("a", { class: "chip", href: url, target: "_blank", rel: "noopener" }, "Læs afgørelsen på mfkn.naevneneshus.dk ↗")),
    el("div", { class: "gitter" }, el("div", {}, venstre), el("div", {}, hoejre)));
  henvisningsnet(net, i, d);
  MFKN.hent("naboer").then(nb => {
    const aa = ((nb.afg || [])[i] || [[]])[0];
    fyld(lignende, aa.length ? el("ul", { class: "liste" }, aa.slice(0, 6).map(([j]) => afgRaekke(j)))
      : el("p", { class: "meta" }, "Ingen tydeligt lignende afgørelser."));
  }).catch(() => lignende.closest(".kort")?.remove());
}

function henvisningsnet(boks, i, d) {
  const a = afg(i);
  const ud = (d.ud || []).map(([t, k, u]) => ({ t, k, u, retning: "ud" }));
  const ind = (d.ind || []).map(([t, k, u]) => ({ t, k, u, retning: "ind" }));
  if (!ud.length && !ind.length) { boks.append(el("p", { class: "meta" }, "Ingen henvisninger til eller fra andre afgørelser er fundet.")); return; }
  const info = h => h.t >= 0 ? { dato: afg(h.t).dato, jnr: afg(h.t).jnr, titel: afg(h.t).titel, niveau: afg(h.t).niveau, href: `#/afg/${afg(h.t).id}` }
    : (() => { const e = ekstern(-1 - h.t); return { dato: e.dato, jnr: e.key, titel: e.tekst, niveau: e.niveau, ekstern: true }; })();
  const alle = [...ud, ...ind].map(h => Object.assign(h, info(h)));
  const visSagshist = el("input", { type: "checkbox" });
  const tegn = () => {
    const vis = alle.filter(h => visSagshist.checked || h.k !== 3);
    const medDato = vis.filter(h => h.dato);
    const W = bredde(boks), x0 = 16, x1 = W - 16;
    const skala = tidsskala([a.dato, ...medDato.map(h => h.dato)], x0, x1);
    const pts = { ud: [], ind: [] };
    medDato.forEach(h => { h.x = skala(h.dato); pts[h.retning].push(h); });
    const ru = stabl(pts.ud, 13), ri = stabl(pts.ind, 13);
    const top = 34, bandU = Math.max(1, ru) * 13 + 22, bandI = Math.max(1, ri) * 13 + 22;
    const cy = top + bandU + 6, H = cy + bandI + 34;
    const svg = sv("svg", { class: "diagram", width: W, height: H, viewBox: `0 0 ${W} ${H}`, role: "img",
      "aria-label": `Henvisninger: ${ud.length} fra og ${ind.length} til ${a.jnr}` });
    aarAkse(svg, skala, H - 22, top - 6);
    svg.append(sv("text", { x: x0, y: 14, class: "bane" }, `Henviser til (${pts.ud.length})`));
    svg.append(sv("text", { x: x0, y: H - 40, class: "bane" }, `Henvist til af (${pts.ind.length})`));
    const fx = skala(a.dato);
    const kanter = sv("g", {}), prikker = sv("g", {});
    for (const h of [...pts.ud, ...pts.ind]) {
      h.y = h.retning === "ud" ? cy - 18 - h.raekke * 13 : cy + 18 + h.raekke * 13;
      const my = (cy + h.y) / 2;
      kanter.append(sv("path", { class: `kant k${h.k}`, d: `M${fx},${cy} C${fx},${my} ${h.x},${my} ${h.x},${h.y}`, opacity: h.k === 3 ? .7 : .55 }));
      const r = h.niveau === 0 ? 6 : 4.5;
      const g = sv("g", { class: `k${h.k}` },
        sv("circle", { class: "hit", cx: h.x, cy: h.y, r: 12 }),
        h.ekstern ? sv("circle", { class: "ring", cx: h.x, cy: h.y, r: r - 1 }) : sv("circle", { class: "prik", cx: h.x, cy: h.y, r }));
      prikker.append(interaktiv(g, () => [
        el("div", { class: "v" }, `${h.jnr || "(ukendt)"}${h.dato ? " · " + fmtDato(h.dato) : ""}`),
        el("div", {}, h.titel),
        el("div", { class: "s k" + h.k }, el("span", { class: "key" }), KAT[h.k], h.ekstern ? " · ikke i databasen" : "", h.niveau >= 0 ? ` · ${NIVEAU[h.niveau]}` : ""),
        h.u ? el("div", { class: "s", style: "margin-top:.3rem" }, `“${h.u}”`) : null], h.href));
      if (h.niveau === 0 && !h.ekstern) prikker.append(sv("text", { x: h.x + 8, y: h.y + 4 }, h.jnr.split(",")[0]));
    }
    svg.append(kanter, prikker);
    svg.append(sv("line", { class: "akse", x1: fx, x2: fx, y1: top, y2: H - 22, opacity: .6 }));
    svg.append(sv("circle", { class: "fokus", cx: fx, cy, r: 7 }));
    svg.append(sv("text", { class: "fokus-tekst", x: fx + (fx > W - 160 ? -11 : 11), y: cy + 4, "text-anchor": fx > W - 160 ? "end" : "start" }, a.jnr.split(",")[0]));
    const uden = vis.length - medDato.length;
    tegning.replaceChildren(svg);
    if (uden) tegning.append(el("p", { class: "meta" }, `${uden} henvisning(er) uden dato vises kun i tabellen.`));
  };
  const tegning = el("div");
  const key = (k, txt) => el("span", { class: `k${k}` }, sv("svg", { width: 18, height: 8 }, sv("line", { x1: 0, x2: 18, y1: 4, y2: 4, "stroke-dasharray": k === 3 ? "2 3" : k === 1 ? "5 3" : null })), txt);
  const kats = new Set(alle.map(h => h.k));
  visSagshist.addEventListener("change", tegn);
  boks.append(
    el("p", { class: "meta" }, "Tidslinje: tidligere afgørelser, som denne henviser til, over midten; senere afgørelser, der henviser til den, under. Klik for at åbne. Stor prik = principiel."),
    el("div", { class: "forklaring" }, [0, 1, 2, 3].filter(k => kats.has(k)).map(k => key(k, KAT[k])),
      el("span", {}, sv("svg", { width: 12, height: 12 }, sv("circle", { class: "r", cx: 6, cy: 6, r: 4 })), "Ikke i databasen"),
      kats.has(3) ? el("label", {}, visSagshist, "Vis samme sagsforløb") : null),
    tegning);
  tegn();
  new ResizeObserver(() => tegn()).observe(boks);
  // tabelvisning
  const raekke = h => el("tr", {}, el("td", { class: "tal" }, fmtDato(h.dato)),
    el("td", {}, h.href ? el("a", { href: h.href }, h.jnr) : h.jnr, el("div", { class: "uddrag" }, h.titel)),
    el("td", {}, KAT[h.k]), el("td", { class: "uddrag" }, h.u || ""));
  boks.append(el("details", {}, el("summary", {}, `Vis alle ${alle.length} henvisninger som tabel`),
    ["ud", "ind"].map(r => {
      const l = alle.filter(h => h.retning === r).sort((x, y) => (x.dato || "").localeCompare(y.dato || ""));
      return l.length ? [el("h3", {}, r === "ud" ? "Henviser til" : "Henvist til af"),
        el("table", { class: "tabel" }, el("thead", {}, el("tr", {}, el("th", {}, "Dato"), el("th", {}, "Sag"), el("th", {}, "Sammenhæng"), el("th", {}, "Uddrag"))),
          el("tbody", {}, l.map(raekke)))] : null;
    })));
}

// --- praksislinje
// Modellens tekster henviser til retsspørgsmål som [uuid#rsN, ...] [uuid#rsN]; vis hver klump som én kort
// henvisning: de første journalnumre som links, resten bag "+N".
const RS_REF = /(?:\s*\[(?:[0-9a-f][0-9a-f-]{35}#rs\d+(?:,\s*)?)+\])+/g;
const RS_ID = /([0-9a-f][0-9a-f-]{35})#rs\d+/g;
function henvisningsklump(ids) {
  const link = id => el("a", { href: `#/afg/${id}` }, afg(afgIdx.get(id)).jnr.split(",")[0]);
  const forst = ids.slice(0, 2), rest = ids.slice(2);
  const span = el("span", { class: "refs" }, "(", forst.map((id, k) => [k ? ", " : "", link(id)]));
  if (rest.length) {
    const mere = el("button", { class: "linkknap", type: "button", title: "Vis alle" }, `\u00a0+${rest.length}`);
    mere.addEventListener("click", () => mere.replaceWith(...rest.flatMap(id => [", ", link(id)])));
    span.append(mere);
  }
  span.append(")");
  return span;
}
function medHenvisninger(tekst) {
  if (!tekst) return [];
  const ud = [];
  let sidst = 0;
  for (const m of tekst.matchAll(RS_REF)) {
    ud.push(tekst.slice(sidst, m.index));
    const ids = [...new Set([...m[0].matchAll(RS_ID)].map(x => x[1]).filter(id => afgIdx.has(id)))];
    if (ids.length) ud.push(" ", henvisningsklump(ids));
    sidst = m.index + m[0].length;
  }
  ud.push(tekst.slice(sidst));
  return ud;
}

const QA_FELT = { titel: "titel", gaeldende_praksis: "gældende praksis", udvikling: "udvikling", styrke: "styrke", aktualitet: "aktualitet", aktualitet_begrundelse: "aktualitetsbegrundelse" };
const qaTekst = q => q.rettet && q.rettet.length ? "Kontrolleret og rettet" : q.vurdering === "korrekt" ? "Kontrolleret" : "Kontrolleret: fejl fundet";
async function plSide(id) {
  const i = plIdx.get(id);
  if (i == null) return side("Ukendt", el("h1", {}, "Praksislinjen findes ikke i eksporten"));
  const p = pl(i);
  const d = await plDetalje(i);
  const tl = el("div");
  const udsagn = d.udsagn || [];
  const rolleliste = r => {
    const l = udsagn.filter(u => u[1] === r).slice().reverse();
    if (!l.length) return null;
    return [el("h3", {}, `${ROLLE[r]} (${l.length})`), el("ul", { class: "liste" }, l.map(([a, , nr, tekst]) => {
      const citat = el("div");
      return el("li", {},
        el("div", { class: "meta" }, el("span", { class: "tal" }, fmtDato(afg(a).dato)), " · ", afgLink(a), " · ", afg(a).udfald.join(", ")),
        el("div", {}, tekst),
        el("details", { ontoggle: async e => {
          if (!e.target.open || citat.childElementCount) return;
          const rs = ((await afgDetalje(a)).rs || [])[nr - 1];
          citat.replaceChildren(rs ? [el("div", { class: "meta" }, rs.s), rs.c ? el("blockquote", {}, rs.c) : el("p", { class: "meta" }, "Intet citat.")] : el("p", { class: "meta" }, "Ikke fundet."));
        } }, el("summary", {}, "Vis spørgsmål og citat"), citat));
    }))];
  };
  side(p.titel,
    el("div", { class: "eyebrow" }, "Praksislinje"),
    el("h1", {}, p.titel),
    el("div", { class: "chips" }, el("span", { class: "chip" }, STYRKE[p.styrke] || "–"), el("span", { class: "chip tal" }, `${p.antal} afgørelser`),
      el("span", { class: "chip tal" }, `${fmtDato(p.fra)} – ${fmtDato(p.til)}`), aktChip(p.akt),
      d.senest ? el("span", { class: "chip tal" }, `Senest bekræftet ${fmtDato(d.senest)}`) : null,
      d.qa ? el("span", { class: "chip", title: d.qa.begrundelse || "" }, qaTekst(d.qa)) : null),
    d.qa && d.qa.vurdering !== "korrekt" ? el(d.qa.rettet && d.qa.rettet.length ? "p" : "div", { class: d.qa.rettet && d.qa.rettet.length ? "meta" : "advarsler" },
      d.qa.rettet && d.qa.rettet.length
        ? `Linjen er kontrolleret mod afgørelserne${d.qa.dato ? " " + fmtDato(d.qa.dato) : ""} og rettet (${d.qa.rettet.map(f => QA_FELT[f] || f).join(", ")}). `
        : el("strong", {}, "Kontrollen fandt fejl, som endnu ikke er rettet: "), d.qa.begrundelse || "") : null,
    p.dublet >= 0 ? el("p", { class: "advarsler" }, "Næsten samme regel som ", plLink(p.dublet), ", som har den stærkeste dokumentation.") : null,
    el("div", { class: "gitter" },
      el("div", {},
        kort(el("h2", {}, "Gældende praksis"), el("p", {}, medHenvisninger(d.gp)),
          d.udv ? [el("h3", {}, "Udvikling"), el("p", {}, medHenvisninger(d.udv))] : null),
        kort(el("h2", {}, "Tidslinje"), tl),
        kort(el("h2", {}, "Afgørelserne bag linjen"), [0, 1, 2].map(rolleliste))),
      el("div", {},
        kort(el("h2", {}, "Aktualitet"), el("div", { class: "chips" }, aktChip(p.akt)), d.akt_begr ? el("p", {}, medHenvisninger(d.akt_begr)) : null,
          d.advarsler && d.advarsler.length ? el("div", { class: "advarsler" }, el("div", { class: "status" }, statusIkon("advarsel"), el("strong", {}, "Advarsler")),
            el("ul", {}, d.advarsler.map(a => el("li", {}, a)))) : null,
          el("p", { class: "meta" }, "Advarslerne er beregnet ud fra lovhistorikken og alderen på den seneste bekræftelse.")),
        d.ov && d.ov.length ? kort(el("h2", {}, "Overlappende praksislinjer"), el("ul", { class: "liste" }, d.ov.slice(0, 12).map(([j, s, dub]) =>
          el("li", {}, plLink(j), el("div", { class: "meta" }, dub ? "Næsten samme regel" : "Beslægtet", ` · lighed ${Math.round(s * 100)} %`))))) : null,
        (d.best && d.best.length) || (d.emner && d.emner.length) ? kort(el("h2", {}, "Vedrører"),
          el("div", { class: "chips" }, (d.best || []).map(b => el("a", { class: "chip", href: `#/best/${encodeURIComponent(best(b).key)}` }, best(b).label)),
            (d.emner || []).map(e => el("span", { class: "chip" }, e))),
          d.gruppe ? el("p", { class: "meta" }, "Gruppe: ", d.gruppe) : null) : null)));
  plTidslinje(tl, udsagn, d.lovskift || []);
}

function plTidslinje(boks, udsagn, lovskift) {
  const med = udsagn.filter(u => afg(u[0]).dato);
  if (!med.length) { boks.append(el("p", { class: "meta" }, "Ingen daterede afgørelser.")); return; }
  const roller = [0, 1, 2].filter(r => med.some(u => u[1] === r));
  const liste = el("div");
  const tegn = () => {
    const W = bredde(boks), x0 = 92, x1 = W - 14;
    // aksen fortsætter til senere lovskift, så det ses, når praksis ikke er bekræftet efter et skift
    const datoer = med.map(u => afg(u[0]).dato), foerste = datoer.reduce((a, b) => (a < b ? a : b));
    const skala = tidsskala([...datoer, ...lovskift.map(l => l[0]).filter(d => d > foerste)], x0, x1);
    let y = 30;
    const baner = roller.map(r => {
      const pts = med.filter(u => u[1] === r).map(u => ({ u, x: skala(afg(u[0]).dato) }));
      const n = stabl(pts, 11, 4);
      const b = { r, pts, y0: y, h: Math.max(26, n * 11 + 14) };
      y += b.h + 6;
      return b;
    });
    const H = y + 26;
    const svg = sv("svg", { class: "diagram", width: W, height: H, viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": "Tidslinje over afgørelserne bag praksislinjen" });
    aarAkse(svg, skala, H - 22, 22);
    const synlige = lovskiftLinjer(svg, skala, lovskift, 12, H - 22);
    for (const b of baner) {
      svg.append(sv("text", { class: "bane", x: 0, y: b.y0 + b.h / 2 + 4 }, ROLLE[b.r]));
      for (const p of b.pts) {
        const cy = b.y0 + 12 + p.raekke * 11;
        const a = afg(p.u[0]);
        const g = sv("g", { class: `r${b.r}` }, sv("circle", { class: "hit", cx: p.x, cy, r: 11 }), sv("circle", { class: "prik", cx: p.x, cy, r: 4.5 }));
        svg.append(interaktiv(g, () => [el("div", { class: "v" }, `${a.jnr} · ${fmtDato(a.dato)}`), el("div", { class: "s" }, a.udfald.join(", ")),
          el("div", { style: "margin-top:.25rem" }, p.u[3] || a.titel)], `#/afg/${a.id}`));
      }
    }
    boks.replaceChildren(el("p", { class: "meta" }, "Hver prik er en afgørelse. Nummererede streger er lovskift; hold musen over dem for at se hvilke."), svg);
    liste.replaceChildren(...[lovskiftListe(synlige)].filter(Boolean));
    boks.append(liste);
  };
  tegn();
  new ResizeObserver(() => tegn()).observe(boks);
}

// --- bestemmelse
async function bestSide(key) {
  const i = bestIdx.get(key);
  if (i == null) return side("Ukendt", el("h1", {}, "Bestemmelsen findes ikke i eksporten"));
  const b = best(i);
  const d = await bestDetalje(i);
  const graf = el("div");
  const afgs = (d.afg || []).slice().reverse();
  const pls = (d.pl || []).slice().sort((x, y) => (Math.max(0, IX.pl[x][2]) - Math.max(0, IX.pl[y][2])) || IX.pl[y][6] - IX.pl[x][6])
    .filter(j => IX.pl[j][8] < 0 || !(d.pl || []).includes(IX.pl[j][8]));
  side(b.label,
    el("div", { class: "eyebrow" }, el("a", { href: "#/bestemmelser" }, "Bestemmelser"), " · ", IX.retsakter[IX.best[i][5]][1]),
    el("h1", {}, b.label),
    el("div", { class: "chips" }, el("span", { class: "chip tal" }, `${tal(afgs.length)} afgørelser`), el("span", { class: "chip tal" }, `${pls.length} praksislinjer`),
      d.familie ? el("span", { class: "chip" }, `Lovfamilie: ${d.familie}`) : null),
    kort(el("h2", {}, "Afgørelser pr. år"), graf),
    el("div", { class: "to-kol" },
      kort(el("h2", {}, `Praksislinjer (${pls.length})`), pls.length ? flere(pls, j => plRaekke(j), 25) : el("p", { class: "meta" }, "Ingen praksislinjer.")),
      kort(el("h2", {}, `Afgørelser (${afgs.length})`), el("p", { class: "meta" }, "Nyeste først. Afgørelser, der henviser til bestemmelsen, har den som hjemmel, eller hvis retsspørgsmål angår den. «Hjemmel» betyder, at bestemmelsen er anvendt som hjemmel for afgørelsen."),
        flere(afgs, ([a, hj]) => afgRaekke(a, hj ? el("div", { class: "meta" }, "Hjemmel") : null), 25))));
  aarsSoejler(graf, afgs.map(([a, hj]) => [afg(a).dato, hj]), d.lovskift || []);
}

function aarsSoejler(boks, datoer, lovskift) {
  const med = datoer.filter(([d]) => d);
  if (!med.length) { boks.append(el("p", { class: "meta" }, "Ingen daterede afgørelser.")); return; }
  const pr = {};
  med.forEach(([d, hj]) => { const y = +d.slice(0, 4); pr[y] = pr[y] || [0, 0]; pr[y][0]++; pr[y][1] += hj; });
  const aar = Object.keys(pr).map(Number);
  const lo = Math.min(...aar), hi = Math.max(...aar);
  const liste = el("div");
  const tegn = () => {
    const W = bredde(boks), x0 = 36, x1 = W - 10, top = 26, bund = 190, H = bund + 26;
    const maks = Math.max(...Object.values(pr).map(v => v[0]));
    const trinY = maks > 50 ? 20 : maks > 20 ? 10 : maks > 8 ? 5 : maks > 4 ? 2 : 1;
    const ymaks = Math.ceil(maks / trinY) * trinY;
    const yv = v => bund - v / ymaks * (bund - top - 8);
    const skala = tidsskala([`${lo}-01-01`, `${hi}-12-31`], x0, x1);
    const svg = sv("svg", { class: "diagram", width: W, height: H, viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": "Antal afgørelser pr. år" });
    for (let v = 0; v <= ymaks; v += trinY) {
      svg.append(sv("line", { class: v ? "gitterlinje" : "akse", x1: x0, x2: x1, y1: yv(v), y2: yv(v) }));
      svg.append(sv("text", { x: x0 - 6, y: yv(v) + 4, "text-anchor": "end", class: "tal" }, v));
    }
    const slot = (skala.fraAar(lo + 1) - skala.fraAar(lo));
    const bw = Math.min(24, slot - 4);
    const span = skala.hi - skala.lo, trin = span > 24 ? 5 : span > 10 ? 2 : 1;
    for (let y = skala.lo; y < skala.hi; y++) {
      const cx = skala.fraAar(y + .5);
      if (y % trin === 0) svg.append(sv("text", { x: cx, y: bund + 15, "text-anchor": "middle", class: "tal" }, y));
      const v = pr[y];
      if (!v) continue;
      const yt = yv(v[0]), h = bund - yt, r = Math.min(4, h, bw / 2);
      const sti = `M${cx - bw / 2},${bund} V${yt + r} Q${cx - bw / 2},${yt} ${cx - bw / 2 + r},${yt} H${cx + bw / 2 - r} Q${cx + bw / 2},${yt} ${cx + bw / 2},${yt + r} V${bund} Z`;
      const g = sv("g", {}, sv("rect", { class: "hit", x: cx - slot / 2, y: top, width: slot, height: bund - top }), sv("path", { class: "bar", d: sti }));
      svg.append(interaktiv(g, () => [el("div", { class: "v tal" }, `${v[0]} afgørelser`), el("div", { class: "s" }, `${y}${v[1] ? ` · ${v[1]} med bestemmelsen som hjemmel` : ""}`)]));
    }
    const synlige = lovskiftLinjer(svg, skala, lovskift, 12, bund);
    boks.replaceChildren(svg);
    liste.replaceChildren(...[lovskiftListe(synlige)].filter(Boolean));
    boks.append(liste);
  };
  tegn();
  new ResizeObserver(() => tegn()).observe(boks);
}

// --- lister
function principielleSide(fane) {
  const vaelg = el("select", {}, el("option", { value: "0" }, "Principielle"), el("option", { value: "1" }, "+ sandsynligt principielle"), el("option", { value: "2" }, "+ muligt principielle"));
  const omr = el("select", {}, el("option", { value: "" }, "Alle lovområder"), IX.lovomraader.map((l, k) => el("option", { value: k }, l)));
  const ud = el("div");
  const tegnAfg = () => {
    const n = +vaelg.value, o = omr.value;
    const ids = IX.afg.map((r, i) => i).filter(i => IX.afg[i][6] >= 0 && IX.afg[i][6] <= n && (o === "" || IX.afg[i][5].includes(+o)))
      .sort((a, b) => IX.afg[b][7] - IX.afg[a][7]);
    ud.replaceChildren(el("p", { class: "meta" }, `${tal(ids.length)} afgørelser, efter score.`), ...flere(ids, i => afgRaekke(i, el("div", { class: "meta tal" }, `score ${IX.afg[i][7]}`))));
  };
  vaelg.addEventListener("change", tegnAfg); omr.addEventListener("change", tegnAfg);
  const eksterne = IX.ekstern.map((r, e) => e).filter(e => IX.ekstern[e][6] >= 2).sort((a, b) => IX.ekstern[b][6] - IX.ekstern[a][6]);
  side("Principielle afgørelser",
    el("h1", {}, "Principielle afgørelser"),
    el("p", { class: "meta" }, "Markeringen er beregnet: hvor mange senere afgørelser henviser til sagen, og hvordan (i nævnets begrundelse tæller mest; samme sagsforløb tæller ikke), om den er afgjort af nævnet, om den ændrer praksis, og om den er ledende i fast praksis. Kildens egen markering af principafgørelser er tom."),
    el("div", { class: "chips" }, el("a", { class: "chip", href: "#/principielle" }, "I databasen"), el("a", { class: "chip", href: "#/principielle/eksterne" }, "Sager uden for databasen")),
    fane === "eksterne"
      ? kort(el("h2", {}, "Ofte citerede sager, der ikke er i databasen"), el("p", { class: "meta" }, "Fx afgørelser fra før databasen, andre nævn eller domme. Tallet er antal henvisninger (uden samme sagsforløb)."),
        el("table", { class: "tabel" }, el("thead", {}, el("tr", {}, el("th", {}, "Sag"), el("th", { class: "tal" }, "Henvisninger"))),
          el("tbody", {}, eksterne.slice(0, 200).map(e => { const x = ekstern(e); return el("tr", {}, el("td", {}, x.key, el("div", { class: "uddrag" }, x.tekst)), el("td", { class: "tal" }, x.antal)); }))))
      : kort(el("div", { class: "filtre" }, el("label", {}, "Niveau ", vaelg), el("label", {}, "Lovområde ", omr)), ud));
  if (fane !== "eksterne") tegnAfg();
}

function praksislinjerSide() {
  const styrke = el("select", {}, el("option", { value: "" }, "Alle"), STYRKE.map((s, k) => el("option", { value: k }, s)));
  const akt = el("select", {}, el("option", { value: "" }, "Alle"), el("option", { value: "0" }, "Gældende uden advarsler"), el("option", { value: "1" }, "Usikker eller med advarsler"));
  const dub = el("input", { type: "checkbox", checked: true });
  const filt = el("input", { type: "text", placeholder: "Filtrér på ord i titlen" });
  const ud = el("div");
  const tegn = () => {
    const t = tokens(filt.value), h = hoestak().pl;
    const ids = IX.pl.map((r, i) => i).filter(i => {
      const r = IX.pl[i];
      if (styrke.value !== "" && r[2] !== +styrke.value) return false;
      if (akt.value === "0" && (r[5] !== 0 || r[7])) return false;
      if (akt.value === "1" && !(r[5] === 1 || r[7])) return false;
      if (dub.checked && r[8] >= 0) return false;
      return t.every(x => har(h[i], x));
    }).sort((a, b) => Math.max(0, IX.pl[a][2]) - Math.max(0, IX.pl[b][2]) || IX.pl[b][6] - IX.pl[a][6]);
    ud.replaceChildren(el("p", { class: "meta" }, `${tal(ids.length)} praksislinjer.`), ...flere(ids, i => plRaekke(i)));
  };
  [styrke, akt, dub].forEach(x => x.addEventListener("change", tegn));
  filt.addEventListener("input", tegn);
  side("Praksislinjer", el("h1", {}, "Praksislinjer"),
    el("p", { class: "meta" }, "Maskinlavede synteser af nævnets praksis på tværs af afgørelser. Hver linje bygger på konkrete afgørelser (ledende, støttende, afvigende), som du kan åbne."),
    kort(el("div", { class: "filtre" }, el("label", {}, "Styrke ", styrke), el("label", {}, "Aktualitet ", akt), el("label", {}, dub, "Skjul dubletter"), filt), ud));
  tegn();
}

const TYPE_NAVN = { lov: "Love", bekendtgoerelse: "Bekendtgørelser", direktiv: "EU-direktiver", forordning: "EU-forordninger",
                    konvention: "Konventioner" };
// "miljøbeskyttelsesloven § 42" -> "§ 42" (under lovens overskrift)
const kortLabel = b => { const rk = IX.retsakter[IX.best[b][5]][0]; const k = IX.best[b][0];
                         return k.startsWith(rk) && k.length > rk.length ? k.slice(rk.length).trim() : IX.best[b][1]; };

function bestemmelserSide() {
  const filt = el("input", { type: "text", placeholder: "Filtrér, fx mbl § 42 eller habitatbekendtgørelsen" });
  const ud = el("div");
  const tegn = () => {
    const t = tokens(filt.value), h = hoestak().best;
    // indekset er allerede sorteret efter lovgivning: type, lov, paragraf
    const ids = IX.best.map((r, i) => i).filter(i => t.every(x => har(h[i], x) || har(norm(IX.retsakter[IX.best[i][5]][1]), x)));
    const love = new Map();
    for (const i of ids) { const r = IX.best[i][5]; if (!love.has(r)) love.set(r, []); love.get(r).push(i); }
    const typer = new Map();
    for (const [r, l] of love) { const ty = IX.retsakter[r][2]; if (!typer.has(ty)) typer.set(ty, []); typer.get(ty).push([r, l]); }
    const aaben = t.length > 0 || love.size <= 3;
    fyld(ud,
      el("p", { class: "meta" }, `${tal(ids.length)} bestemmelser i ${tal(love.size)} ${love.size === 1 ? "retsakt" : "retsakter"}, ordnet efter lovgivning og paragraf.`),
      el("div", { class: "chips" }, [...typer.keys()].map(ty => el("a", { class: "chip", href: "#", onclick: e => {
        e.preventDefault(); document.getElementById(`type-${ty}`)?.scrollIntoView({ behavior: "smooth" }); } }, TYPE_NAVN[ty] || "Andre"))),
      [...typer].map(([ty, l]) => [
        el("h2", { id: `type-${ty}`, style: "margin-top:1.2rem" }, TYPE_NAVN[ty] || "Andre"),
        l.map(([r, bs]) => el("details", { class: "lov", open: aaben },
          el("summary", {}, el("span", { class: "lovnavn" }, IX.retsakter[r][1]),
            el("span", { class: "meta tal" }, ` · ${bs.length} ${bs.length === 1 ? "bestemmelse" : "bestemmelser"}`)),
          el("table", { class: "tabel" }, el("thead", {}, el("tr", {}, el("th", {}, "Bestemmelse"), el("th", { class: "tal" }, "Afgørelser"), el("th", { class: "tal" }, "Praksislinjer"))),
            el("tbody", {}, bs.map(b => el("tr", {}, el("td", {}, el("a", { href: `#/best/${encodeURIComponent(best(b).key)}` }, kortLabel(b))),
              el("td", { class: "tal" }, best(b).nAfg), el("td", { class: "tal" }, best(b).nPl)))))))]),
      ids.length ? null : el("p", {}, "Ingen bestemmelser matcher."));
  };
  filt.addEventListener("input", tegn);
  side("Bestemmelser", el("h1", {}, "Bestemmelser"),
    el("p", { class: "meta" }, "Bestemmelser, som mindst to afgørelser eller en praksislinje henviser til, ordnet efter lov og paragraf. Klik på en lov for at folde den ud."),
    kort(el("div", { class: "filtre" }, filt), ud));
  tegn();
}

// ------------------------------------------------------------------ router
async function rute() {
  skjulTip();
  const h = decodeURIComponent(location.hash.replace(/^#\/?/, ""));
  const [del, ...rest] = h.split("/");
  const arg = rest.join("/");
  document.querySelectorAll(".top nav a").forEach(a => a.classList.toggle("aktiv", a.getAttribute("href") === `#/${del}`));
  try {
    if (del === "afg") await afgSide(arg);
    else if (del === "pl") await plSide(arg);
    else if (del === "best") await bestSide(arg);
    else if (del === "soeg") soegeside(arg);
    else if (del === "principielle") principielleSide(arg);
    else if (del === "praksislinjer") praksislinjerSide();
    else if (del === "bestemmelser") bestemmelserSide();
    else if (del === "spoerg") await spoergSide();
    else forside();
  } catch (e) {
    side("Fejl", el("h1", {}, "Noget gik galt"), el("p", {}, String(e.message || e)));
  }
}

MFKN.indeksKlar.then(ix => {
  IX = ix;
  afgIdx = new Map(IX.afg.map((r, i) => [r[0], i]));
  plIdx = new Map(IX.pl.map((r, i) => [r[0], i]));
  bestIdx = new Map(IX.best.map((r, i) => [r[0], i]));
  document.getElementById("eksporteret").textContent = `Data eksporteret ${ix.eksporteret}.`;
  document.getElementById("soegform").addEventListener("submit", e => {
    e.preventDefault();
    location.hash = `#/soeg/${encodeURIComponent(document.getElementById("soeg").value.trim())}`;
  });
  window.addEventListener("hashchange", rute);
  rute();
});
