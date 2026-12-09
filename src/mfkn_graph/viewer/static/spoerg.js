/* Spørg med dokument: upload en rapport og spørg Claude op mod praksisdata.
   Virker kun, når siden er åbnet som Claude-artifact (claude.use("sample")); ellers vises en forklaring.
   Dokumentet læses i browseren og sendes kun til Claude som en del af et spørgsmål. Intet gemmes. */
"use strict";

const SAMPLE = window.claude && typeof window.claude.use === "function"
  ? window.claude.use("sample").catch(() => null) : Promise.resolve(null);

// ------------------------------------------------------------------ dokumenter -> dele {nr, titel, tekst}
const MAKS_DEL = 12000;
const ryd = t => t.replace(/­/g, "").replace(/[ \t]+/g, " ").replace(/ *\n */g, "\n").replace(/\n{3,}/g, "\n\n").trim();
function delStor(titel, tekst) { // del for store afsnit op ved afsnitsskift
  const ud = [];
  let rest = tekst;
  while (rest.length > MAKS_DEL) {
    let k = rest.lastIndexOf("\n\n", MAKS_DEL);
    if (k < MAKS_DEL / 2) k = rest.lastIndexOf("\n", MAKS_DEL);
    if (k < MAKS_DEL / 2) k = MAKS_DEL;
    ud.push(rest.slice(0, k));
    rest = rest.slice(k).trim();
  }
  if (rest) ud.push(rest);
  return ud.map((t, n) => ({ titel: ud.length > 1 ? `${titel} (${n + 1}/${ud.length})` : titel, tekst: t }));
}
function nummerer(dele) { return dele.filter(d => d.tekst.trim()).map((d, n) => ({ nr: n + 1, titel: d.titel, tekst: d.tekst })); }

async function laesPdf(fil) {
  const sider = await DokumentLaeser.pdf(await fil.arrayBuffer());
  const dele = sider.map((raa, n) => {
    const t = ryd(raa).replace(/\n+(?=[a-zæøå(])/g, " "); // linjer, der fortsætter en sætning, samles
    const foerste = (t.split("\n").find(l => l.trim().length > 3) || "").slice(0, 70);
    return { titel: `Side ${n + 1}${foerste ? `: ${foerste}` : ""}`, tekst: t };
  });
  const tegn = dele.reduce((s, d) => s + d.tekst.length, 0);
  if (!sider.length) throw new Error("Kunne ikke finde siderne i PDF'en. Brug Word-filen, eller indsæt teksten nedenfor.");
  if (tegn < 50 * sider.length && tegn < 2000)
    throw new Error("PDF'en indeholder næsten ingen læsbar tekst – den er måske scannet eller bruger skrifttyper, siden ikke kan afkode. Brug Word-filen, eller indsæt teksten nedenfor.");
  // tjek for uafkodet tekst (mange kontroltegn eller private tegn)
  const alle = dele.map(d => d.tekst).join("");
  const skidt = (alle.match(/[\u0000-\u0008\u000e-\u001f\ue000-\uf8ff\ufffd]/g) || []).length;
  if (skidt > alle.length * .1)
    throw new Error("Teksten i PDF'en kunne ikke afkodes ordentligt. Brug Word-filen, eller indsæt teksten nedenfor.");
  return { type: "PDF", enhed: "side", dele: nummerer(dele) };
}

async function laesDocx(fil) {
  const raa = await DokumentLaeser.docx(await fil.arrayBuffer());
  return { type: "Word", enhed: "del", dele: nummerer(raa.flatMap(d => delStor(d.titel, ryd(d.tekst)))) };
}

function laesTekst(tekst) {
  const t = ryd(tekst);
  return { type: "Tekst", enhed: "del", dele: nummerer(delStor("Tekst", t).map((d, n) => ({
    titel: (d.tekst.split("\n").find(l => l.trim()) || `Del ${n + 1}`).slice(0, 80), tekst: d.tekst }))) };
}

async function laesFil(fil) {
  const ext = (fil.name.split(".").pop() || "").toLowerCase();
  let d;
  if (ext === "pdf") d = await laesPdf(fil);
  else if (ext === "docx") d = await laesDocx(fil);
  else if (ext === "doc") throw new Error("Gamle .doc-filer kan ikke læses. Gem dokumentet som .docx eller PDF.");
  else if (["txt", "md", "csv", "json", "xml", "htm", "html"].includes(ext) || (fil.type || "").startsWith("text/")) d = laesTekst(await fil.text());
  else throw new Error("Filtypen understøttes ikke. Brug PDF, Word (.docx) eller en tekstfil.");
  if (!d.dele.length) throw new Error("Der blev ikke fundet nogen tekst i filen.");
  d.navn = fil.name;
  d.tegn = d.dele.reduce((s, x) => s + x.tekst.length, 0);
  return d;
}

const flertal = (n, en, flere) => `${tal(n)} ${n === 1 ? en : flere}`;
const antalDele = doc => doc.enhed === "side" ? flertal(doc.dele.length, "side", "sider") : flertal(doc.dele.length, "del", "dele");
const delNavn = (doc, nr) => `${doc.enhed === "side" ? "Side" : "Del"} ${nr}`;
const delTekst = (doc, d) => `[${delNavn(doc, d.nr)}${doc.enhed === "side" ? "" : `: ${d.titel}`}]\n${d.tekst}`;
const HELT_MED = 100000; // dokumenter op til så mange tegn sendes med i sin helhed
function dokFuldt(doc) { return doc.dele.map(d => delTekst(doc, d)).join("\n\n"); }
function dokOversigt(doc) {
  return doc.dele.map(d => `${delNavn(doc, d.nr)}${doc.enhed === "side" ? d.titel.replace(/^Side \d+/, "") : `: ${d.titel}`} (${d.tekst.length} tegn)`).join("\n");
}
// udtog af et stort dokument: begyndelsen, afsnit med vurderinger/konklusioner og sætninger med lovhenvisninger
function dokUdtog(doc, maks) {
  const valgt = new Set();
  let brugt = 0;
  const tag = d => { if (valgt.has(d.nr) || brugt + d.tekst.length > maks) return; valgt.add(d.nr); brugt += d.tekst.length; };
  doc.dele.slice(0, 3).forEach(tag);
  doc.dele.filter(d => /sammenfat|resum|konklu|vurdering|indstilling|afgørelse|ikke-teknisk/i.test(d.titel)).forEach(tag);
  const paragraffer = [];
  for (const d of doc.dele) {
    if (valgt.has(d.nr)) continue;
    for (const s of d.tekst.split(/(?<=[.!?])\s+/)) if (/§|artikel \d|direktiv/i.test(s)) paragraffer.push(`(${delNavn(doc, d.nr)}) ${s.trim().slice(0, 400)}`);
  }
  const ps = [];
  let pb = 0;
  for (const p of paragraffer) { if (brugt + pb + p.length > maks) break; ps.push(p); pb += p.length; }
  return doc.dele.filter(d => valgt.has(d.nr)).map(d => delTekst(doc, d)).join("\n\n") +
    (ps.length ? `\n\n[Sætninger med lovhenvisninger fra resten af dokumentet]\n${ps.join("\n")}` : "");
}

// ------------------------------------------------------------------ fuldtekstsøgning (BM25) i praksisdata
const STOP = new Set(("og i at er en et den det de til af på for med som ikke der kan skal har om var eller fra ved efter " +
  "være været blevet blive bliver jf stk nr samt også hvis så da sig sin sine deres dette disse denne hvor hvad når over under " +
  "mod inden uden kun alle andre anden andet mv mm m.v bl.a fx herunder ud op ind men eks dog skulle kunne vil ville have havde " +
  "nævnet nævnets klagenævnet afgørelse afgørelsen afgørelser kommunen kommunens " +
  "jeg vi du mig os min mit mine vores hvordan hvorfor hvilke hvilken hvilket hvem hvornår gøre gør gjort håndtere håndteres " +
  "opmærksom ift iht vedr angående nævnspraksis praksis spørgsmål hej tak bør burde må").split(" "));
const ENDELSER = ["erne", "ernes", "enes", "ene", "ens", "ets", "ers", "er", "en", "et", "es", "e", "s"];
function stam(w) {
  for (const e of ENDELSER) if (w.length - e.length >= 3 && w.endsWith(e)) { w = w.slice(0, -e.length); break; }
  return w.slice(0, 9);
}
const ordliste = t => (String(t || "").toLowerCase().match(/[a-zæøåéü0-9]+/g) || []).filter(w => w.length > 1 && !STOP.has(w)).map(stam);

function bygBm25(tekster) {
  const post = new Map(), dl = new Float32Array(tekster.length);
  let total = 0;
  tekster.forEach((t, i) => {
    const ord = ordliste(t);
    dl[i] = ord.length; total += ord.length;
    const tf = new Map();
    for (const w of ord) tf.set(w, (tf.get(w) || 0) + 1);
    for (const [w, n] of tf) { let p = post.get(w); if (!p) post.set(w, p = []); p.push(i, n); }
  });
  return { post, dl, avg: total / Math.max(1, tekster.length), N: tekster.length };
}
function bm25(ix, q, maks = 10, filter) {
  const k1 = 1.2, b = 0.75, sc = new Map();
  for (const w of new Set(ordliste(q))) {
    const p = ix.post.get(w);
    if (!p) continue;
    const df = p.length / 2, idf = Math.log(1 + (ix.N - df + .5) / (df + .5));
    for (let k = 0; k < p.length; k += 2) {
      const i = p[k], tf = p[k + 1];
      sc.set(i, (sc.get(i) || 0) + idf * tf * (k1 + 1) / (tf + k1 * (1 - b + b * ix.dl[i] / ix.avg)));
    }
  }
  return [...sc].filter(([i]) => !filter || filter(i)).sort((a, b) => b[1] - a[1]).slice(0, maks);
}
let SOEGEIX;
async function soegeindeks() {
  if (SOEGEIX) return SOEGEIX;
  const [ft, nab] = await Promise.all([MFKN.hent("fuldtekst"), MFKN.hent("naboer").catch(() => null)]);
  SOEGEIX = {
    nab, // semantiske naboer: nab.afg[i] = [[afg, %]..], [[pl, %]..]]; nab.pl[j] = [[pl, %]..], [[afg, %]..]]
    afg: bygBm25(IX.afg.map((r, i) => `${r[3]} ${r[3]} ${r[1]} ${r[5].map(u => IX.lovomraader[u]).join(" ")} ${ft.afg[i] || ""}`)),
    pl: bygBm25(IX.pl.map((r, i) => `${r[1]} ${r[1]} ${ft.pl[i] || ""}`)),
    ft,
  };
  return SOEGEIX;
}

// ------------------------------------------------------------------ opslag (bruges af pakken og af Claudes værktøjer)
const afkort = (s, n) => { s = String(s || ""); return s.length > n ? s.slice(0, n - 1).trimEnd() + "…" : s; };
const aar = d => (d || "").slice(0, 4);
const refsTilMarkoer = t => String(t || "").replace(RS_REF, m => " " + [...new Set([...m.matchAll(RS_ID)].map(x => x[1]))].map(id => `{afg:${id}}`).join(" "));
const plKort = j => { const p = pl(j); return { id: p.id, titel: p.titel, styrke: STYRKE[p.styrke] || "ukendt",
  periode: `${aar(p.fra)}–${aar(p.til)}`, antal_afgoerelser: p.antal, aktualitet: AKT[p.akt] || "ukendt",
  ...(p.adv ? { har_advarsler: true } : {}), ...(p.dublet >= 0 ? { dublet_af: pl(p.dublet).id } : {}) }; };
const afgKort = i => { const a = afg(i); return { id: a.id, jnr: a.jnr.split(",")[0], dato: a.dato, titel: afkort(a.titel, 160),
  udfald: a.udfald.join(", "), ...(a.niveau >= 0 ? { principiel: NIVEAU[a.niveau] } : {}) }; };

function findBestemmelse(tekst) {
  const q = String(tekst || "").toLowerCase().replace(/[{}]/g, "").replace(/^best:/, "")
    .replace(/\bartikel\s*/g, "art. ").replace(/§§/g, "§").replace(/,?\s*(stk\.|nr\.|litra)\s*\S+/g, "")
    .replace(/(\d)\s*([a-z])\b/g, "$1 $2").replace(/(loven|lov|bekendtgørelsen|direktivet|forordningen|konventionen)s\b/g, "$1").trim();
  if (!q) return -1;
  const lq = q.toLowerCase();
  if (bestIdx.has(lq)) return bestIdx.get(lq);
  const r = soeg(q.replace(/((?:§|art\.|bilag)\s*\d+(?:\s?[a-z]\b)?).*$/, "$1"), 8).best;
  if (!r.ids.length) return -1;
  // kræv, at paragraf-/artikelnummeret stemmer, hvis der er et
  const m = lq.match(/(?:§|art\.?|bilag)\s*(\d+)(?:\s?([a-z])\b)?/);
  if (!m) return r.ids[0];
  const slutter = nr => b => new RegExp(`(§|art\\.|bilag) ${nr}$`).test(IX.best[b][0]);
  const med = m[2] ? r.ids.find(slutter(`${m[1]} ${m[2]}`)) : undefined; // "§ 19 a" – eller "§ 33 i loven"
  const uden = r.ids.find(slutter(m[1]));
  return med ?? uden ?? -1;
}

async function bestemmelseInfo(b) {
  const d = await bestDetalje(b);
  const pls = (d.pl || []).filter(j => IX.pl[j][8] < 0)
    .sort((x, y) => (Math.max(0, IX.pl[x][2]) - Math.max(0, IX.pl[y][2])) || IX.pl[y][6] - IX.pl[x][6]);
  return { d, pls };
}

// lokale søgninger -> materiale til Claude (praksislinjer og afgørelser, med markører)
// semantisk udvidelse: de stærkeste træf trækker deres naboer med (vægtet med lighed)
function udvid(ix, plS, afgS) {
  if (!ix.nab) return 0;
  const add = (m, k, v) => m.set(k, (m.get(k) || 0) + v);
  const topP = [...plS].sort((a, b) => b[1] - a[1]).slice(0, 12), topA = [...afgS].sort((a, b) => b[1] - a[1]).slice(0, 12);
  const foer = plS.size + afgS.size;
  for (const [j, sc] of topP) {
    const [pp, pa] = ix.nab.pl[j] || [[], []];
    pp.forEach(([k, l]) => { if (IX.pl[k][8] < 0) add(plS, k, sc * .35 * l / 100); });
    pa.slice(0, 4).forEach(([a, l]) => add(afgS, a, sc * .25 * l / 100));
  }
  for (const [a, sc] of topA) {
    const [aa, ap] = ix.nab.afg[a] || [[], []];
    aa.slice(0, 5).forEach(([k, l]) => add(afgS, k, sc * .35 * l / 100));
    ap.forEach(([j, l]) => { if (IX.pl[j][8] < 0) add(plS, j, sc * .3 * l / 100); });
  }
  return plS.size + afgS.size - foer;
}

// Claude (hurtig model) vælger de mest relevante blandt kandidaterne; fejler det, bruges søgescoren
async function udvaelg(sample, signal, plan, plIds, afgIds, ix) {
  const pk = plIds.map((j, n) => `p${n}: ${pl(j).titel} — ${afkort(ix.ft.pl[j], 160)}`);
  const ak = afgIds.map((a, n) => `a${n}: ${afg(a).jnr.split(",")[0]} (${aar(afg(a).dato)}) ${afkort(afg(a).titel, 130)} — ${afkort(ix.ft.afg[a], 120)}`);
  const svar = await sample.json(`Du udvælger materiale til en juridisk analyse af praksis fra Miljø- og Fødevareklagenævnet.
SPØRGSMÅL: ${plan.spoergsmaal}
${plan.beskrivelse ? `SAGEN: ${plan.beskrivelse}\n` : ""}${plan.soegninger?.length ? `PROBLEMSTILLINGER: ${plan.soegninger.join("; ")}\n` : ""}
Vælg de praksislinjer (højst 24) og afgørelser (højst 16), der er mest relevante for at besvare spørgsmålet, mest relevante først. Udelad det, der kun ligner på ordene. Svar kun med JSON: {"praksislinjer": ["p3", "p0"], "afgoerelser": ["a5"]}

PRAKSISLINJER:
${pk.join("\n")}

AFGØRELSER:
${ak.join("\n")}`, { modelTier: "quick", signal });
  const vaelg = (liste, praefiks, ids, maks) => [...new Set((Array.isArray(liste) ? liste : []).map(x => String(x).trim())
    .filter(x => x.startsWith(praefiks)).map(x => ids[+x.slice(1)]).filter(x => x != null))].slice(0, maks);
  return { pl: vaelg(svar && svar.praksislinjer, "p", plIds, 24), afg: vaelg(svar && svar.afgoerelser, "a", afgIds, 16) };
}

async function bygPakke(plan, doc, status, sample, signal) {
  const ix = await soegeindeks();
  const plS = new Map(), afgS = new Map(), bests = [];
  const add = (m, k, v) => m.set(k, (m.get(k) || 0) + v);
  for (const t of (plan.bestemmelser || []).slice(0, 15)) {
    const b = findBestemmelse(t);
    if (b < 0 || bests.includes(b)) continue;
    bests.push(b);
    const { d, pls } = await bestemmelseInfo(b);
    pls.slice(0, 8).forEach((j, n) => add(plS, j, 3 - n * .2));
    (d.afg || []).filter(([, hj]) => hj).slice(-4).forEach(([a]) => add(afgS, a, 1));
  }
  const soegninger = [...(plan.soegninger || []).slice(0, 10), plan.spoergsmaal].filter(Boolean);
  for (const q of soegninger) {
    bm25(ix.pl, q, 10, j => IX.pl[j][8] < 0).forEach(([j], n) => add(plS, j, 2 - n * .12));
    bm25(ix.afg, q, 8).forEach(([a], n) => add(afgS, a, 1.5 - n * .12));
  }
  const nye = udvid(ix, plS, afgS);
  const kandP = [...plS].sort((a, b) => b[1] - a[1]).slice(0, 70).map(x => x[0]);
  const kandA = [...afgS].sort((a, b) => b[1] - a[1]).slice(0, 50).map(x => x[0]);
  status?.(`Fandt ${bests.length} bestemmelser og ${kandP.length} praksislinjer og ${kandA.length} afgørelser som kandidater` +
    (nye ? ` (${nye} via lignende sager)` : ""));
  let plIds = kandP.slice(0, 24), afgIds = kandA.slice(0, 16);
  if (sample && (kandP.length > 24 || kandA.length > 16)) {
    status?.("Claude udvælger de mest relevante kandidater");
    try {
      const v = await udvaelg(sample, signal, plan, kandP, kandA, ix);
      if (v.pl.length >= 5) plIds = v.pl;
      if (v.afg.length >= 3) afgIds = v.afg;
      status?.(`Udvalgt: ${plIds.length} praksislinjer og ${afgIds.length} afgørelser`);
    } catch (err) {
      if (err && (err.code === "cancelled" || LUK_FOR.has(err.code))) throw err;
      status?.("Udvælgelsen mislykkedes – bruger søgningens rækkefølge");
    }
  }
  const linjer = [];
  if (bests.length) linjer.push("BESTEMMELSER (fundet i dokumentet/spørgsmålet):",
    ...bests.map(b => `{best:${IX.best[b][0]}} – ${IX.best[b][2]} afgørelser, ${IX.best[b][3]} praksislinjer`), "");
  linjer.push("PRAKSISLINJER (kandidater fra søgningen; maskinlavede synteser af nævnets praksis):");
  for (const j of plIds) {
    const k = plKort(j);
    linjer.push(`{pl:${k.id}} ${k.titel}\n  ${k.styrke}, ${k.periode}, ${k.antal_afgoerelser} afgørelser, aktualitet: ${k.aktualitet}${k.har_advarsler ? " (har advarsler)" : ""}\n  ${afkort(ix.ft.pl[j], 1100)}`);
  }
  linjer.push("", "AFGØRELSER (kandidater fra søgningen):");
  for (const a of afgIds) {
    const k = afgKort(a);
    linjer.push(`{afg:${k.id}} ${k.jnr}, ${fmtDato(k.dato)}, ${k.udfald || "udfald ukendt"}${k.principiel ? `, ${k.principiel}` : ""} – ${k.titel}\n  ${afkort(ix.ft.afg[a], 550)}`);
  }
  return { tekst: linjer.join("\n"), set: new Set([...plIds.map(j => pl(j).id), ...afgIds.map(a => afg(a).id)]), bests };
}

// ------------------------------------------------------------------ Claudes værktøjer
function passer(obj, maks = 24000) { // hold værktøjssvar under grænsen ved at afkorte de længste tekster
  let s = JSON.stringify(obj);
  for (let n = 0; s.length > maks && n < 40; n++) {
    let laengst = null, lv = 200;
    (function gaa(o) { for (const k in o) { const v = o[k]; if (typeof v === "string" && v.length > lv) { laengst = [o, k]; lv = v.length; } else if (v && typeof v === "object") gaa(v); } })(obj);
    if (!laengst) break;
    laengst[0][laengst[1]] = afkort(laengst[0][laengst[1]], Math.floor(lv * .6));
    s = JSON.stringify(obj);
  }
  return obj;
}

function vaerktoejer(st) {
  const sete = ids => ids.forEach(id => st.set.add(id));
  const log = t => st.log?.(t);
  const tools = [
    { name: "soeg_praksis",
      description: "Fritekstsøgning i praksisdata (titler, resuméer, retsspørgsmål og praksislinjernes tekst). Returnerer de bedste praksislinjer og afgørelser med id. Brug korte søgninger med fagord, fx 'støj vindmøller naboer' eller 'screening kumulation'. Journalnumre kan også søges.",
      inputSchema: { type: "object", properties: { soegning: { type: "string" }, fra_aar: { type: "integer", description: "Kun afgørelser fra dette år eller senere (valgfrit)" } }, required: ["soegning"] },
      async execute(inp) {
        const q = String(inp.soegning || "").trim();
        if (!q) throw new Error("Tom søgning");
        log(`Søger: ${q}`);
        const ix = await soegeindeks();
        const fra = +inp.fra_aar || 0;
        const lex = soeg(q, 5);
        const okAar = a => !fra || +aar(IX.afg[a][2]) >= fra;
        const afgOrd = [...new Set([...lex.afg.ids.filter(okAar), ...bm25(ix.afg, q, 12, okAar).map(x => x[0])])].slice(0, 9);
        const plOrd = [...new Set([...lex.pl.ids, ...bm25(ix.pl, q, 10, j => IX.pl[j][8] < 0).map(x => x[0])])].slice(0, 7);
        // semantisk: naboer til de bedste ordtræf fylder listerne op
        const nabP = ix.nab ? [...plOrd.slice(0, 3).flatMap(j => ix.nab.pl[j][0]), ...afgOrd.slice(0, 3).flatMap(a => ix.nab.afg[a][1])]
          .sort((x, y) => y[1] - x[1]).map(x => x[0]).filter(j => IX.pl[j][8] < 0) : [];
        const nabA = ix.nab ? [...afgOrd.slice(0, 3).flatMap(a => ix.nab.afg[a][0]), ...plOrd.slice(0, 3).flatMap(j => ix.nab.pl[j][1])]
          .sort((x, y) => y[1] - x[1]).map(x => x[0]).filter(okAar) : [];
        const afgIds = [...new Set([...afgOrd, ...nabA])].slice(0, 12);
        const plIds = [...new Set([...plOrd, ...nabP])].slice(0, 10);
        const ud = { praksislinjer: plIds.map(plKort), afgoerelser: afgIds.map(afgKort),
          bestemmelser: lex.best.ids.slice(0, 5).map(b => IX.best[b][0]) };
        sete([...ud.praksislinjer.map(x => x.id), ...ud.afgoerelser.map(x => x.id)]);
        return passer(ud);
      } },
    { name: "hent_bestemmelse",
      description: "Slå en lovbestemmelse op, fx 'miljøbeskyttelsesloven § 33' eller 'habitatdirektivet art. 6'. Returnerer praksislinjerne om bestemmelsen (stærkeste først), de nyeste afgørelser og lovskift (ændringer af loven), der kan påvirke ældre praksis.",
      inputSchema: { type: "object", properties: { bestemmelse: { type: "string" } }, required: ["bestemmelse"] },
      async execute(inp) {
        const b = findBestemmelse(inp.bestemmelse);
        if (b < 0) throw new Error(`Bestemmelsen '${inp.bestemmelse}' findes ikke i data. Prøv lovens fulde navn og paragraf, eller soeg_praksis.`);
        log(`Slår op: ${IX.best[b][1]}`);
        const { d, pls } = await bestemmelseInfo(b);
        const afgs = (d.afg || []).slice(-12).reverse();
        const ud = { bestemmelse: IX.best[b][0], antal_afgoerelser: IX.best[b][2], praksislinjer: pls.slice(0, 14).map(plKort),
          nyeste_afgoerelser: afgs.map(([a, hj]) => ({ ...afgKort(a), ...(hj ? { hjemmel: true } : {}) })),
          lovskift: (d.lovskift || []).map(([dato, t]) => `${dato}: ${t}`) };
        sete([...ud.praksislinjer.map(x => x.id), ...ud.nyeste_afgoerelser.map(x => x.id)]);
        return passer(ud);
      } },
    { name: "hent_lignende",
      description: "Find afgørelser og praksislinjer, der indholdsmæssigt ligner en given afgørelse eller praksislinje (semantisk lighed beregnet ud fra teksternes betydning, ikke ordene). Brug det til at finde sammenlignelige sager, også når de bruger andre ord. Angiv id fra {afg:...} eller {pl:...}.",
      inputSchema: { type: "object", properties: { id: { type: "string" } }, required: ["id"] },
      async execute(inp) {
        const ix = await soegeindeks();
        if (!ix.nab) throw new Error("Lighedsdata er ikke tilgængelige i denne eksport.");
        const id = String(inp.id || "").replace(/^\{?(afg|pl):|\}$/g, "").trim();
        let aa, pp, navn;
        if (afgIdx.has(id)) { const i = afgIdx.get(id); [aa, pp] = ix.nab.afg[i]; navn = afg(i).jnr.split(",")[0]; }
        else if (plIdx.has(id)) { const j = plIdx.get(id); [pp, aa] = ix.nab.pl[j]; navn = afkort(pl(j).titel, 60); }
        else throw new Error(`Ukendt id '${id}'.`);
        log(`Finder sager, der ligner ${navn}`);
        const ud = { afgoerelser: aa.slice(0, 8).map(([a, l]) => ({ ...afgKort(a), lighed: l })),
          praksislinjer: pp.filter(([j]) => IX.pl[j][8] < 0).slice(0, 5).map(([j, l]) => ({ ...plKort(j), lighed: l })) };
        sete([...ud.afgoerelser.map(x => x.id), ...ud.praksislinjer.map(x => x.id)]);
        return passer(ud);
      } },
    { name: "hent_praksislinjer",
      description: "Hent op til 4 praksislinjer i detaljer: gældende praksis, udvikling, aktualitet og advarsler, og de afgørelser linjen bygger på (rolle og praksisudsagn). Brug id'erne fra {pl:...}.",
      inputSchema: { type: "object", properties: { ids: { type: "array", items: { type: "string" }, maxItems: 4 } }, required: ["ids"] },
      async execute(inp) {
        const ids = [].concat(inp.ids || []).map(String).slice(0, 4);
        const ud = [];
        for (const id of ids) {
          const j = plIdx.get(id.replace(/^\{?pl:|\}$/g, ""));
          if (j == null) { ud.push({ id, fejl: "findes ikke" }); continue; }
          log(`Læser praksislinje: ${afkort(pl(j).titel, 70)}`);
          const d = await plDetalje(j);
          const us = (d.udsagn || []).slice().sort((x, y) => x[1] - y[1] || (afg(y[0]).dato || "").localeCompare(afg(x[0]).dato || "")).slice(0, 12);
          ud.push({ ...plKort(j), gaeldende_praksis: refsTilMarkoer(d.gp), udvikling: d.udv ? refsTilMarkoer(d.udv) : undefined,
            aktualitet_begrundelse: d.akt_begr ? refsTilMarkoer(d.akt_begr) : undefined, senest_bekraeftet: d.senest,
            advarsler: d.advarsler, bestemmelser: (d.best || []).slice(0, 8).map(b => IX.best[b][0]),
            afgoerelser: us.map(([a, r, , t]) => ({ id: afg(a).id, jnr: afg(a).jnr.split(",")[0], dato: afg(a).dato, rolle: ROLLE[r], udsagn: afkort(t, 300) })),
            lovskift: (d.lovskift || []).slice(-4).map(([dato, t]) => `${dato}: ${t}`) });
          sete([id, ...us.map(u => afg(u[0]).id), ...[...`${d.gp} ${d.udv || ""} ${d.akt_begr || ""}`.matchAll(RS_ID)].map(x => x[1])]);
        }
        return passer(ud);
      } },
    { name: "hent_afgoerelser",
      description: "Hent op til 4 afgørelser i detaljer: resumé, udfald, myndighed, retsspørgsmål med nævnets svar og ordrette citater, og hvilke praksislinjer de indgår i. Brug id'erne fra {afg:...}.",
      inputSchema: { type: "object", properties: { ids: { type: "array", items: { type: "string" }, maxItems: 4 } }, required: ["ids"] },
      async execute(inp) {
        const ids = [].concat(inp.ids || []).map(String).slice(0, 4);
        const ud = [];
        for (const id of ids) {
          const i = afgIdx.get(id.replace(/^\{?afg:|\}$/g, ""));
          if (i == null) { ud.push({ id, fejl: "findes ikke" }); continue; }
          const a = afg(i);
          log(`Læser afgørelse ${a.jnr.split(",")[0]}`);
          const d = await afgDetalje(i);
          ud.push({ ...afgKort(i), jnr: a.jnr, lovomraade: a.lovomr.join(", "), afgjort_af: d.naevn == null ? undefined : d.naevn ? "Nævnet" : "Formanden/sekretariatet",
            myndighed: (d.myndighed || []).join(", ") || undefined, emner: (d.emner || []).join(", ") || undefined,
            resume: d.resume, praksisaendring: d.aendring || undefined,
            retsspoergsmaal: (d.rs || []).slice(0, 5).map(r => ({ spoergsmaal: r.s, svar: afkort(r.sv, 500), praksisudsagn: r.u || undefined,
              citat: r.c ? afkort(r.c, 350) : undefined, citat_kontrolleret: r.c ? !!r.v : undefined })),
            praksislinjer: (d.pl || []).slice(0, 5).map(([j, r]) => ({ id: pl(j).id, titel: afkort(pl(j).titel, 100), rolle: ROLLE[r] })),
            url: `https://mfkn.naevneneshus.dk/afgoerelse/${a.id}` });
          sete([a.id, ...(d.pl || []).slice(0, 5).map(([j]) => pl(j).id)]);
        }
        return passer(ud);
      } },
    { name: "hent_begrundelse",
      description: "Hent nævnets begrundelse (afsnittene med nævnets vurdering og afgørelse) i fuld tekst for én afgørelse. Brug den, når du vil citere eller kontrollere præcis hvad nævnet lagde vægt på. Lange tekster kommer i dele: brug fra_tegn fra svaret for at læse videre.",
      inputSchema: { type: "object", properties: { id: { type: "string" }, fra_tegn: { type: "integer", description: "Start ved dette tegn (valgfrit, til lange tekster)" } }, required: ["id"] },
      async execute(inp) {
        const id = String(inp.id || "").replace(/^\{?afg:|\}$/g, "").trim();
        const i = afgIdx.get(id);
        if (i == null) throw new Error("Afgørelsen findes ikke: " + id);
        const a = afg(i);
        log(`Læser nævnets begrundelse i ${a.jnr.split(",")[0]}`);
        const b = await begrundelse(i).catch(() => null);
        if (!b) return { id, fejl: "Teksten er ikke med i datasættet. Brug hent_afgoerelser for resumé og retsspørgsmål." };
        sete([a.id]);
        const fra = Math.max(0, +inp.fra_tegn || 0), DEL = 18000;
        const del = b.tekst.slice(fra, fra + DEL);
        return { id: a.id, jnr: a.jnr, dato: a.dato, titel: a.titel, indhold: b.kunVurdering ? "nævnets vurdering og afgørelse" : "hele afgørelsen (ingen afsnitsoverskrifter)",
          tegn_i_alt: b.tekst.length, fra_tegn: fra, tekst: del, naeste_fra_tegn: fra + DEL < b.tekst.length ? fra + DEL : undefined };
      } },
  ];
  if (st.doc && st.doc.tegn > HELT_MED) {
    const doc = st.doc;
    tools.push(
      { name: "laes_dokument",
        description: `Læs brugerens dokument ('${afkort(doc.navn, 60)}', ${antalDele(doc)}). Angiv fra og til (nummer i oversigten). Højst ca. 20.000 tegn pr. kald.`,
        inputSchema: { type: "object", properties: { fra: { type: "integer" }, til: { type: "integer" } }, required: ["fra"] },
        execute(inp) {
          const fra = Math.max(1, +inp.fra || 1), til = Math.min(doc.dele.length, Math.max(fra, +inp.til || fra));
          log(`Læser ${delNavn(doc, fra)}${til > fra ? `–${til}` : ""} i dokumentet`);
          let t = "", n = fra;
          for (; n <= til; n++) { const x = delTekst(doc, doc.dele[n - 1]); if (t && t.length + x.length > 20000) break; t += (t ? "\n\n" : "") + x; }
          if (t.length > 20000) t = t.slice(0, 20000) + "\n[… afkortet]";
          return n <= til ? `${t}\n\n[Stoppet før ${delNavn(doc, n)} – læs videre med fra=${n}]` : t;
        } },
      { name: "soeg_i_dokument",
        description: "Søg efter ord i brugerens dokument. Returnerer de steder (side/del og uddrag), hvor ordene står.",
        inputSchema: { type: "object", properties: { soegning: { type: "string" } }, required: ["soegning"] },
        execute(inp) {
          const q = String(inp.soegning || "").trim();
          log(`Søger i dokumentet: ${q}`);
          const ix = doc.ix || (doc.ix = bygBm25(doc.dele.map(d => `${d.titel} ${d.tekst}`)));
          const ord = new Set(ordliste(q));
          return bm25(ix, q, 8).map(([k]) => {
            const d = doc.dele[k];
            const saet = d.tekst.split(/(?<=[.!?])\s+/).filter(s => ordliste(s).some(w => ord.has(w))).slice(0, 3);
            return { del: delNavn(doc, d.nr), titel: afkort(d.titel, 80), uddrag: saet.map(s => afkort(s, 300)) };
          });
        } });
  }
  return tools;
}

// ------------------------------------------------------------------ prompter
const REGLER = `Du er research-assistent for miljøkonsulenter og svarer på dansk ud fra praksis fra Miljø- og Fødevareklagenævnet (MFKN) og forgængerne (Natur- og Miljøklagenævnet m.fl.). Praksisdata står nedenfor, og du kan slå mere op med værktøjerne.

Regler:
- Byg kun udsagn om praksis på praksislinjer og afgørelser, du har set i materialet eller i værktøjssvar. Gæt aldrig id'er, journalnumre eller datoer.
- Henvis med markørerne præcis som i data: {pl:<id>} for praksislinjer, {afg:<id>} for afgørelser og {best:<nøgle>} for bestemmelser. Siden laver dem om til links med journalnummer og titel, så skriv ikke journalnummeret ved siden af markøren.
- Søgningen er ordbaseret; brug flere formuleringer og hent_lignende for at finde sammenlignelige sager, der bruger andre ord.
- Praksislinjer er maskinlavede synteser. Underbyg vigtige konklusioner med konkrete afgørelser (slå dem op med hent_afgoerelser eller hent_praksislinjer, når det betyder noget for svaret). Brug hent_begrundelse, når du vil citere nævnet ordret eller kontrollere præcis hvad nævnet lagde vægt på; citér kun ordret fra tekst, du har fået.
- Vær opmærksom på aktualitet: lovskift efter afgørelserne, praksislinjer med "Usikker"/"Forladt" eller advarsler, og gamle afgørelser. Sig det, når det har betydning.
- Henvis til brugerens dokument med side- eller delnummer, fx "(Side 12)".
- Siger data ikke noget om spørgsmålet, så sig det klart i stedet for at fylde ud med almen viden. Almen juridisk viden må gerne bruges som baggrund, men skal holdes adskilt fra det, praksis viser.
- Form: Start med en kort konklusion (2–4 sætninger). Derefter afsnit med "## " overskrifter og punktlister med "- ". Brug **fed** sparsomt. Ingen tabeller. Slut med "## Forbehold" i 1–3 punkter.`;

function planPrompt(spm, doc) {
  const dokdel = doc ? `\n\nDOKUMENT: ${doc.navn} (${doc.type}, ${antalDele(doc)})\n${doc.tegn > 120000 ? dokUdtog(doc, 60000) : dokFuldt(doc)}` : "";
  return `Du forbereder en søgning i en database over afgørelser og praksislinjer fra Miljø- og Fødevareklagenævnet. Læs brugerens spørgsmål${doc ? " og dokument" : ""} og svar kun med JSON i denne form:
{"beskrivelse": "1-2 sætninger: hvad handler ${doc ? "dokumentet" : "spørgsmålet"} om (projekt, sted, myndighed, problemstilling)",
 "bestemmelser": ["miljøbeskyttelsesloven § 33", "habitatbekendtgørelsen § 6"],
 "soegninger": ["støj vindmøller naboer", "screening kumulation"]}
- bestemmelser: højst 15 lovbestemmelser, som ${doc ? "dokumentet bygger på eller" : "spørgsmålet"} rejser spørgsmål efter. Skriv lovens fulde navn i bestemt form og paragraffen, fx "naturbeskyttelsesloven § 3", "miljøvurderingsloven § 21", "habitatdirektivet art. 6".
- soegninger: 5-10 korte søgninger (2-5 fagord) efter de problemstillinger, hvor nævnets praksis kan være relevant. Ingen stopord.

SPØRGSMÅL: ${spm}${dokdel}`;
}

// ------------------------------------------------------------------ datoer
const MDR = ["januar", "februar", "marts", "april", "maj", "juni", "juli", "august", "september", "oktober", "november", "december"];
const datoDK = iso => { const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(iso || ""); return m ? `${+m[3]}. ${MDR[+m[2] - 1]} ${m[1]}` : (iso || "ukendt"); };
const nuIso = () => { const d = new Date(), p = n => String(n).padStart(2, "0"); return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}`; };
const tidDK = d => `${datoDK(`${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`)} kl. ${String(d.getHours()).padStart(2, "0")}.${String(d.getMinutes()).padStart(2, "0")}`;
let _nyeste = null;
function datagrundlag() {
  if (!_nyeste) {
    let max = "";
    for (const r of IX.afg) if (r[2] && r[2] > max) max = r[2];
    _nyeste = { nyeste: max, eksporteret: String(IX.eksporteret || "").slice(0, 10) };
  }
  return _nyeste;
}
const grundlagTekst = () => { const g = datagrundlag(); return `afgørelser til og med ${datoDK(g.nyeste)} (data eksporteret ${datoDK(g.eksporteret)})`; };

function hovedPrompt(st, spm) {
  const doc = st.doc;
  const g = datagrundlag();
  let dokdel = "Brugeren har ikke uploadet et dokument.";
  if (doc) dokdel = doc.tegn <= HELT_MED
    ? `BRUGERENS DOKUMENT: ${doc.navn} (${doc.type}, ${antalDele(doc)}). Hele teksten:\n${dokFuldt(doc)}`
    : `BRUGERENS DOKUMENT: ${doc.navn} (${doc.type}, ${antalDele(doc)}, ${doc.tegn} tegn – for stort til at sende helt). Læs mere med laes_dokument og soeg_i_dokument.\nOversigt:\n${afkort(dokOversigt(doc), 15000)}\n\nUdtog:\n${dokUdtog(doc, 50000)}`;
  const datoer = `Dags dato: ${datoDK(nuIso())}. Datagrundlaget rummer ${grundlagTekst()}. Afgørelser efter ${datoDK(g.nyeste)} indgår ikke; nævn datagrundlagets dato under "## Forbehold".`;
  return `${REGLER}\n\n${datoer}\n\n${st.plan?.beskrivelse ? `Kort om sagen: ${st.plan.beskrivelse}\n\n` : ""}${dokdel}\n\n=== PRAKSISMATERIALE ===\n${st.pakke.tekst}\n=== SLUT PÅ MATERIALE ===\n\nSPØRGSMÅL: ${spm}`;
}

// ------------------------------------------------------------------ visning af svar (aldrig som HTML)
function inline(tekst, st) {
  const ud = [];
  const re = /\{(afg|pl|best):([^{}\n]{1,200})\}|\*\*([^*\n]+)\*\*/g;
  let sidst = 0;
  for (const m of tekst.matchAll(re)) {
    ud.push(tekst.slice(sidst, m.index));
    sidst = m.index + m[0].length;
    if (m[3]) { ud.push(el("strong", {}, m[3])); continue; }
    const [, typ, raa] = m, id = raa.trim();
    let link = null, sete = true;
    if (typ === "afg" && afgIdx.has(id)) { const a = afg(afgIdx.get(id)); link = el("a", { href: `#/afg/${id}`, class: "ref", title: a.titel }, a.jnr.split(",")[0] || afkort(a.titel, 40)); sete = st.set.has(id); }
    else if (typ === "pl" && plIdx.has(id)) { link = el("a", { href: `#/pl/${id}`, class: "ref", title: "Praksislinje" }, afkort(pl(plIdx.get(id)).titel, 90)); sete = st.set.has(id); }
    else if (typ === "best") {
      const b = bestIdx.has(id.toLowerCase()) ? bestIdx.get(id.toLowerCase()) : findBestemmelse(id);
      link = b >= 0 ? el("a", { href: `#/best/${encodeURIComponent(IX.best[b][0])}`, class: "ref" }, IX.best[b][1]) : el("span", {}, id);
    }
    if (!link) { ud.push(el("span", { class: "ref-ukendt", title: "Henvisningen findes ikke i datasættet" }, statusIkon("advarsel"), `ukendt henvisning (${afkort(id, 40)})`)); continue; }
    ud.push(link);
    if (!sete) ud.push(el("span", { class: "ref-usete", title: "Claude har ikke slået denne kilde op under analysen – kontrollér den" }, statusIkon("advarsel")));
  }
  ud.push(tekst.slice(sidst));
  return ud;
}
function visSvar(boks, tekst, st) {
  const ud = [];
  let liste = null, ol = false;
  const luk = () => { liste = null; };
  for (const raa of tekst.split("\n")) {
    const l = raa.trimEnd();
    let m;
    if (!l.trim()) { luk(); continue; }
    if ((m = l.match(/^#{1,4}\s+(.*)/))) { luk(); ud.push(el("h3", {}, inline(m[1].replace(/\*\*/g, ""), st))); continue; }
    if ((m = l.match(/^\s*[-*•]\s+(.*)/)) || (m = l.match(/^\s*\d+[.)]\s+(.*)/))) {
      const nyOl = /^\s*\d/.test(l);
      if (!liste || ol !== nyOl) { liste = el(nyOl ? "ol" : "ul", {}); ol = nyOl; ud.push(liste); }
      liste.append(el("li", {}, inline(m[1], st)));
      continue;
    }
    luk();
    ud.push(el("p", {}, inline(l, st)));
  }
  boks.replaceChildren(...ud);
}
function kildeliste(tekst, st) {
  const pls = [], afgs = [];
  for (const m of tekst.matchAll(/\{(afg|pl):([^{}\n]+)\}/g)) {
    const id = m[2].trim();
    if (m[1] === "pl" && plIdx.has(id) && !pls.includes(plIdx.get(id))) pls.push(plIdx.get(id));
    if (m[1] === "afg" && afgIdx.has(id) && !afgs.includes(afgIdx.get(id))) afgs.push(afgIdx.get(id));
  }
  if (!pls.length && !afgs.length) return null;
  return el("details", { class: "kilder" }, el("summary", {}, `Kilder i svaret: ${flertal(pls.length, "praksislinje", "praksislinjer")}, ${flertal(afgs.length, "afgørelse", "afgørelser")}`),
    pls.length ? [el("h3", {}, "Praksislinjer"), el("ul", { class: "liste" }, pls.map(j => plRaekke(j)))] : null,
    afgs.length ? [el("h3", {}, "Afgørelser"), el("ul", { class: "liste" }, afgs.sort((a, b) => (IX.afg[b][2] || "").localeCompare(IX.afg[a][2] || "")).map(i => afgRaekke(i)))] : null);
}

// ------------------------------------------------------------------ side og tilstand
const SP = { doc: null, samtale: [], pakke: null, plan: null, set: new Set(), travl: false, ctl: null, grundig: false,
             samtaleId: null, oprettet: null, gemtDok: null };
const FEJL = {
  not_granted: "Du har ikke givet siden lov til at bruge Claude. Genindlæs siden, hvis du vil prøve igen.",
  sampling_disabled: "Claude er ikke tilgængelig for din konto eller organisation.",
  not_declared: "Siden har ikke adgang til Claude.", capability_disabled: "Claude kan ikke bruges i denne visning.",
  capability_removed: "Claude-appen er for gammel til denne funktion.", tools_unavailable: "Denne visning kan ikke køre opslagsværktøjerne.",
  rate_limited: "For mange forespørgsler lige nu, eller din Claude-brugsgrænse er nået. Prøv igen om lidt.",
  session_expired: "Du skal logge ind i Claude igen.", prompt_too_large: "Dokumentet og samtalen er for store. Start en ny samtale eller brug et mindre dokument.",
  refused: "Claude afviste spørgsmålet. Prøv at formulere det anderledes.", empty_completion: "Claude gav intet svar. Prøv et mere afgrænset spørgsmål.",
  invalid_json: "Claude svarede ikke i det forventede format. Prøv igen.", upstream_error: "Forbindelsen til Claude fejlede. Prøv igen.",
};
const fejltekst = e => FEJL[e && e.code] || (e && e.message) || "Ukendt fejl.";
const LUK_FOR = new Set(["not_granted", "sampling_disabled", "not_declared", "capability_disabled", "capability_removed"]);

const FORSLAG = [
  ["Relevant praksis", "Hvilken praksis fra nævnet er relevant for dette dokument? Gennemgå de vigtigste problemstillinger og de praksislinjer og afgørelser, der knytter sig til hver."],
  ["Klagerisiko", "Gennemgå dokumentet for steder, hvor vurderinger, begrundelser eller fremgangsmåde kan være i strid med eller svagere end nævnets praksis, og hvor en klage derfor kan have gode chancer. Angiv side/del og den praksis, der taler imod."],
  ["Bestemmelser", "Hvilke lovbestemmelser bygger dokumentet på, og hvad siger nævnets praksis om hver af dem? Nævn lovskift, der gør ældre praksis usikker."],
];

async function spoergSide() {
  const status = el("div", { class: "meta" }, "Forbinder til Claude …");
  side("Spørg med dokument",
    el("h1", {}, "Spørg med dokument"),
    el("p", {}, "Upload en rapport, en ansøgning eller et udkast til afgørelse, og spørg Claude, hvad nævnets praksis siger. Claude søger selv i afgørelser, praksislinjer og bestemmelser og henviser til dem, så du kan klikke dig videre."),
    el("p", { class: "meta" }, "Dokumentet læses i din browser og sendes kun til Claude via din egen Claude-konto, når du stiller et spørgsmål. Det gemmes ikke i siden. Følg jeres egne regler for, hvad der må sendes til Claude. Svarene er et researchværktøj, ikke juridisk rådgivning – læs altid selve afgørelserne."),
    status);
  const sample = await SAMPLE;
  if (location.hash.replace(/^#\/?/, "").split("/")[0] !== "spoerg") return; // brugeren har forladt siden
  if (!sample) {
    fyld(status, el("div", { class: "advarsler" }, el("div", { class: "status" }, statusIkon("advarsel"), el("strong", {}, "Kun i Claude")),
      el("p", {}, "Funktionen virker kun, når siden er åbnet som artifact i Claude (claude.ai eller Claude-appen). Den lokale version og zip-filen kan ikke spørge Claude.")));
    return;
  }
  let limits = null;
  try { limits = await sample.limits(); } catch { /* ignoreres */ }
  status.remove();
  app.append(spoergUI(sample, limits));
}

function spoergUI(sample, limits) {
  const kanTools = !!(limits && limits.tools);
  const filinput = el("input", { type: "file", accept: ".pdf,.docx,.txt,.md,.csv,.htm,.html", "aria-label": "Vælg dokument" });
  const dokInfo = el("div", { class: "dokinfo" });
  const drop = el("label", { class: "drop" }, filinput, el("strong", {}, "Vælg fil"), el("span", { class: "meta" }, " eller træk den hertil · PDF, Word (.docx) eller tekst"));
  const spm = el("textarea", { rows: 3, placeholder: "Skriv dit spørgsmål, fx: Er vores vurdering af bilag IV-arter i tråd med nævnets praksis?" });
  if (SP.forudfyld) { spm.value = SP.forudfyld; SP.forudfyld = null; }
  const grundig = el("input", { type: "checkbox", checked: SP.grundig || null });
  const send = el("button", { class: "knap primaer", type: "submit" }, "Spørg");
  const stop = el("button", { class: "knap skjult", type: "button" }, "Stop");
  const ny = el("button", { class: "knap", type: "button" }, "Ny samtale");
  const forslag = el("div", { class: "chips" });
  const samtale = el("div", { class: "samtale" });
  const fejl = el("div", { role: "alert" });
  const eksport = el("div", { class: "kort eksport skjult" }, Eksport.knapper(SP),
    el("p", { class: "meta" }, "Eksportér samtalen for at dele den eller gemme den uden for siden. Er historikken slået fra eller utilgængelig, forsvinder samtalen, når du lukker siden. " +
      "Eksporten indeholder spørgsmål, svar, tidspunkter, datagrundlag og kildeliste med links til afgørelserne – ikke selve dokumentet."));

  const tegnDok = () => {
    const d = SP.doc;
    if (!d && SP.gemtDok) {
      fyld(dokInfo, el("p", { class: "meta" }, `Genåbnet samtale om dokumentet "${SP.gemtDok.navn}". Dokumentet gemmes ikke i historikken, så nye spørgsmål besvares uden det. ` +
        "Vil du spørge ud fra dokumentet igen, så upload det – det starter en ny samtale."));
      fyld(forslag);
      return;
    }
    fyld(dokInfo, d ? [el("div", {}, el("strong", {}, d.navn), el("span", { class: "meta" }, ` · ${d.type} · ${antalDele(d)} · ${tal(d.tegn)} tegn`),
      el("button", { class: "linkknap", type: "button", style: "margin-left:.6rem", onclick: () => { if (SP.travl) return; SP.doc = null; nulstil(); tegnDok(); } }, "Fjern")),
      d.tegn > HELT_MED ? el("div", { class: "meta" }, "Stort dokument: Claude får en oversigt og vigtige udtog og kan selv læse videre i det.") : null] : null);
    fyld(forslag, (d ? FORSLAG : []).map(([lbl, q]) => el("button", { class: "chip knapchip", type: "button", onclick: () => { spm.value = q; spm.focus(); } }, lbl)));
  };
  const nulstil = () => { SP.samtale = []; SP.pakke = null; SP.plan = null; SP.set = new Set();
    SP.samtaleId = null; SP.oprettet = null; SP.gemtDok = null; tegnSamtale(); tegnHistorik(); };
  const tegnSamtale = () => {
    fyld(samtale, SP.samtale.map((t, n) => t.rolle === "bruger"
      ? el("div", { class: "tur bruger" }, el("div", { class: "meta" }, "Du"), el("p", {}, afkort(t.tekst, 600)))
      : (() => {
        const boks = el("div", { class: "svar" });
        t.boks = boks;
        visSvar(boks, t.tekst || "", SP);
        return el("div", { class: "tur claude" }, el("div", { class: "meta" }, "Claude"),
          t.trin && t.trin.length ? el("details", { class: "trin", open: !t.faerdig || null }, el("summary", {}, t.faerdig ? `Opslag undervejs (${t.trin.length})` : "Arbejder …"),
            el("ol", {}, t.trin.map(x => el("li", {}, x)))) : null,
          boks, t.note ? el("p", { class: "meta" }, t.note) : null,
          t.faerdig && t.tid ? el("p", { class: "meta svardato" }, `Besvaret ${tidDK(t.tid)} · Datagrundlag: ${grundlagTekst()}`) : null,
          t.faerdig ? kildeliste(t.tekst || "", SP) : null);
      })()));
    eksport.classList.toggle("skjult", !SP.samtale.some(t => t.rolle !== "bruger" && t.faerdig && t.tekst));
  };
  ny.addEventListener("click", () => { if (!SP.travl) { nulstil(); fejl.replaceChildren(); } });
  stop.addEventListener("click", () => SP.ctl?.abort());
  grundig.addEventListener("change", () => { SP.grundig = grundig.checked; });

  async function vaelgFil(fil) {
    if (!fil || SP.travl) return;
    fejl.replaceChildren();
    fyld(dokInfo, el("div", { class: "meta" }, `Læser ${fil.name} …`));
    try {
      SP.doc = await laesFil(fil);
      nulstil();
      tegnDok();
    } catch (e) {
      SP.doc = null;
      tegnDok();
      fyld(dokInfo, el("p", { class: "advarsler" }, String(e.message || e)));
      indsaet.open = true;
    }
  }
  const indsaetTekst = el("textarea", { rows: 6, placeholder: "Indsæt teksten fra dokumentet her" });
  const indsaet = el("details", { class: "indsaet" }, el("summary", {}, "Indsæt tekst i stedet"), indsaetTekst,
    el("div", { class: "raekke" }, el("button", { class: "knap", type: "button", onclick: () => {
      const t = indsaetTekst.value.trim();
      if (!t || SP.travl) return;
      SP.doc = Object.assign(laesTekst(t), { navn: "Indsat tekst" });
      SP.doc.tegn = SP.doc.dele.reduce((n, x) => n + x.tekst.length, 0);
      indsaetTekst.value = ""; indsaet.open = false;
      nulstil(); tegnDok();
    } }, "Brug teksten")));
  filinput.addEventListener("change", () => vaelgFil(filinput.files[0]));
  drop.addEventListener("dragover", e => { e.preventDefault(); drop.classList.add("over"); });
  drop.addEventListener("dragleave", () => drop.classList.remove("over"));
  drop.addEventListener("drop", e => { e.preventDefault(); drop.classList.remove("over"); vaelgFil(e.dataTransfer.files[0]); });

  const form = el("form", { class: "spoerg-form" }, spm,
    el("div", { class: "raekke" }, send, stop, el("label", { class: "meta" }, grundig, " Grundig analyse (langsommere)"), el("span", { class: "fyld" }), ny));
  form.addEventListener("submit", async e => {
    e.preventDefault();
    const q = spm.value.trim();
    if (!q || SP.travl) return;
    fejl.replaceChildren();
    SP.travl = true; SP.ui.travl(true);
    const ctl = SP.ctl = new AbortController();
    const svar = { rolle: "claude", tekst: "", trin: [], faerdig: false };
    SP.samtale.push({ rolle: "bruger", tekst: q }, svar);
    spm.value = "";
    const trin = t => { svar.trin.push(t); SP.ui.tegnSamtale(); };
    SP.ui.tegnSamtale();
    try {
      const foerste = !SP.pakke;
      if (foerste) {
        trin("Finder bestemmelser og søgeord i " + (SP.doc ? "dokumentet" : "spørgsmålet"));
        let plan = {};
        try {
          plan = await sample.json(planPrompt(q, SP.doc), { modelTier: "quick", signal: ctl.signal }) || {};
        } catch (err) {
          if (err.code === "cancelled" || LUK_FOR.has(err.code) || err.code === "rate_limited") throw err;
          plan = {}; // planen er kun en hjælp: fortsæt med spørgsmålet alene
        }
        SP.plan = { beskrivelse: typeof plan.beskrivelse === "string" ? plan.beskrivelse : "", spoergsmaal: q,
          bestemmelser: Array.isArray(plan.bestemmelser) ? plan.bestemmelser.map(String) : [],
          soegninger: Array.isArray(plan.soegninger) ? plan.soegninger.map(String) : [] };
        trin("Søger i praksisdata" + (SP.plan.soegninger.length ? `: ${SP.plan.soegninger.slice(0, 6).join(" · ")}` : ""));
        SP.pakke = await bygPakke(SP.plan, SP.doc, trin, sample, ctl.signal);
        SP.set = new Set(SP.pakke.set);
        SP.foersteSpm = q;
      }
      trin(SP.grundig ? "Claude analyserer grundigt (kan tage et par minutter)" : "Claude analyserer");
      // samtalen: første tur bærer regler, dokument og materiale; senere ture er kun spørgsmål og svar
      const ture = [];
      SP.samtale.forEach((t, n) => {
        if (t === svar) return;
        if (t.rolle === "bruger") ture.push({ role: "user", content: ture.length ? t.tekst : hovedPrompt(SP, t.tekst) });
        else if (t.tekst) ture.push({ role: "assistant", content: t.tekst });
      });
      while (ture.length > 3 && JSON.stringify(ture).length > 230000) ture.splice(1, 2); // drop ældste ture, aldrig den første
      let ventende = false;
      const { truncated } = await sample(ture, {
        modelTier: SP.grundig ? "complex" : "default", signal: ctl.signal, cache: false,
        tools: kanTools ? vaerktoejer({ doc: SP.doc, set: SP.set, log: trin }) : undefined,
        onText: ({ text }) => {
          svar.tekst = text;
          if (ventende) return;
          ventende = true;
          requestAnimationFrame(() => { ventende = false; if (svar.boks && svar.boks.isConnected) visSvar(svar.boks, svar.tekst, SP); else SP.ui.tegnSamtale(); });
        },
      });
      if (truncated) svar.note = "Svaret blev afbrudt, fordi det blev for langt. Stil et mere afgrænset spørgsmål.";
    } catch (err) {
      if (err && err.text) svar.tekst = err.text;
      if (err && err.code === "cancelled") svar.note = "Stoppet.";
      else {
        svar.note = svar.tekst ? "Svaret blev afbrudt: " + fejltekst(err) : null;
        if (!svar.tekst) SP.samtale.splice(SP.samtale.indexOf(svar) - 1, 2);
        SP.ui.fejl(fejltekst(err));
        if (err && LUK_FOR.has(err.code)) SP.lukket = true;
      }
      if (!svar.tekst && err && err.code === "cancelled") SP.samtale.splice(SP.samtale.indexOf(svar) - 1, 2);
    } finally {
      svar.faerdig = true;
      svar.tid = new Date();
      SP.travl = false; SP.ctl = null; SP.ui.travl(false);
      SP.ui.tegnSamtale();
      if (svar.tekst) Historik.gem(SP).then(() => SP.ui.tegnHistorik());
    }
  });

  // ---------------------------------------------------------------- historik
  const histBoks = el("details", { class: "kort historik skjult" });
  let sletKlar = null;
  const aabn = async id => {
    if (SP.travl) return;
    const r = await Historik.hent(id).catch(() => null);
    if (!r) { SP.ui.fejl("Samtalen kunne ikke hentes."); return; }
    fejl.replaceChildren();
    Object.assign(SP, { samtale: r.samtale, set: r.set, pakke: null, plan: null, doc: null, samtaleId: id, oprettet: r.oprettet, gemtDok: r.dokument });
    tegnDok(); tegnSamtale(); tegnHistorik();
    samtale.scrollIntoView({ behavior: "smooth", block: "start" });
  };
  function tegnHistorik() {
    const H = Historik.H;
    if (H.status === "fra" || H.status === "starter") { histBoks.classList.add("skjult"); return; }
    histBoks.classList.remove("skjult");
    const aaben = histBoks.open;
    const raekker = H.liste.map(x => {
      const sletter = sletKlar === x.id;
      const antal = (x.ture || []).filter(t => t.rolle === "bruger").length;
      return el("li", { class: "histraekke" + (x.id === SP.samtaleId ? " aktiv" : "") },
        el("button", { class: "linkknap histtitel", type: "button", onclick: () => aabn(x.id) }, afkort(x.titel || "Samtale", 140)),
        el("span", { class: "meta" }, [x.opdateret ? tidDK(new Date(x.opdateret)) : "", flertal(antal, "spørgsmål", "spørgsmål"),
          x.dokument && x.dokument.navn ? `dokument: ${afkort(x.dokument.navn, 50)}` : "uden dokument"].filter(Boolean).join(" · ")),
        el("button", { class: "linkknap slet" + (sletter ? " bekraeft" : ""), type: "button", onclick: async () => {
          if (!sletter) { sletKlar = x.id; tegnHistorik(); return; }
          sletKlar = null;
          if (x.id === SP.samtaleId) SP.samtaleId = null;
          await Historik.slet(x.id);
          tegnHistorik();
        } }, sletter ? "Bekræft sletning" : "Slet"));
    });
    const valg = el("input", { type: "checkbox", checked: Historik.slaaetTil || null, onchange: e => Historik.saetTil(e.target.checked) });
    fyld(histBoks,
      el("summary", {}, el("strong", {}, "Dine tidligere samtaler"), el("span", { class: "meta" }, ` (${H.status === "henter" && !H.liste.length ? "henter …" : H.liste.length})`)),
      H.liste.length ? el("ul", { class: "histliste" }, raekker) : el("p", { class: "meta" }, H.status === "henter" ? "Henter historik …" : "Ingen gemte samtaler endnu."),
      H.fejl ? el("p", { class: "advarsler" }, H.fejl) : null,
      H.status === "laes" ? el("p", { class: "meta" }, "Din adgang til siden tillader ikke at gemme nye samtaler. Bed ejeren om at give dig adgang som bidragyder.")
        : el("label", { class: "meta histvalg" }, valg, " Gem mine samtaler automatisk efter hvert svar"),
      el("p", { class: "meta" }, "Historikken gemmes privat på din Claude-konto i denne sides database: kun du kan se den, også sidens ejer kan ikke. " +
        "Det uploadede dokument gemmes ikke, kun dets navn. Samtaler, du sletter, er væk for altid. De nyeste 100 samtaler vises."));
    if (H.liste.length && !histBoks.dataset.aabnet) { histBoks.dataset.aabnet = "1"; histBoks.open = aaben || !SP.samtale.length; }
    else histBoks.open = aaben;
  }
  const afmeld = Historik.lyt(() => {
    if (!histBoks.isConnected) { if (histBoks.dataset.vist) afmeld(); return; }
    histBoks.dataset.vist = "1"; tegnHistorik();
  });
  Historik.klar.then(() => tegnHistorik());

  SP.ui = {
    tegnSamtale, tegnHistorik,
    travl: b => { send.disabled = b; stop.classList.toggle("skjult", !b); if (SP.lukket) form.remove(); },
    fejl: t => fejl.replaceChildren(el("p", { class: "advarsler" }, t)),
  };
  SP.ui.travl(SP.travl);
  tegnDok();
  tegnSamtale();
  tegnHistorik();
  return el("div", {}, histBoks, kort(el("h2", {}, "Dokument (valgfrit)"), drop, dokInfo, indsaet),
    kort(el("h2", {}, "Spørgsmål"), forslag, form, fejl, kanTools ? null : el("p", { class: "meta" }, "Denne visning kan ikke køre opslagsværktøjerne, så Claude svarer kun ud fra det materiale, siden finder på forhånd.")),
    samtale, eksport);
}
