/* Læser tekst ud af Word (.docx) og PDF i browseren uden eksterne biblioteker.
   .docx: zip udpakkes med DecompressionStream, og document.xml fortolkes med DOMParser (indsættes aldrig i siden).
   PDF: en enkel fortolker, der finder siderne, pakker FlateDecode-strømme ud og oversætter tekstoperatorerne
   (Tj, TJ, ', ") via skrifttypernes ToUnicode-tabeller eller WinAnsi. Krypterede og scannede PDF'er kan ikke læses.
   Resultat: liste af {titel, tekst}. */
"use strict";

const DokumentLaeser = (() => {
  const latin1 = by => { let s = ""; for (let i = 0; i < by.length; i += 0x8000) s += String.fromCharCode.apply(null, by.subarray(i, i + 0x8000)); return s; };
  const bytesFra = s => { const b = new Uint8Array(s.length); for (let i = 0; i < s.length; i++) b[i] = s.charCodeAt(i) & 255; return b; };

  async function pakUd(bytes, format) {
    const ds = new DecompressionStream(format);
    const w = ds.writable.getWriter();
    w.write(bytes).catch(() => {});
    w.close().catch(() => {});
    const r = ds.readable.getReader();
    const dele = [];
    let n = 0;
    try {
      for (;;) { const { done, value } = await r.read(); if (done) break; dele.push(value); n += value.length; }
    } catch { /* beskadiget slutning: brug det, der nåede at komme ud */ }
    if (!n) return null;
    const ud = new Uint8Array(n);
    let p = 0;
    for (const d of dele) { ud.set(d, p); p += d.length; }
    return ud;
  }
  async function inflate(bytes) { // zlib (PDF) – med fallback til rå deflate
    return (await pakUd(bytes, "deflate")) || (bytes.length > 2 ? await pakUd(bytes.subarray(2), "deflate-raw") : null);
  }

  // ---------------------------------------------------------------- zip / docx
  async function unzip(buf, vil) {
    const by = new Uint8Array(buf), v = new DataView(buf);
    let eocd = -1;
    for (let i = by.length - 22; i >= Math.max(0, by.length - 66000); i--) if (v.getUint32(i, true) === 0x06054b50) { eocd = i; break; }
    if (eocd < 0) throw new Error("Filen er ikke en gyldig .docx (zip).");
    const antal = v.getUint16(eocd + 10, true);
    let p = v.getUint32(eocd + 16, true);
    const ud = {}, td = new TextDecoder();
    for (let k = 0; k < antal && v.getUint32(p, true) === 0x02014b50; k++) {
      const metode = v.getUint16(p + 10, true), csize = v.getUint32(p + 20, true);
      const nl = v.getUint16(p + 28, true), el = v.getUint16(p + 30, true), kl = v.getUint16(p + 32, true);
      const lokal = v.getUint32(p + 42, true);
      const navn = td.decode(by.subarray(p + 46, p + 46 + nl));
      p += 46 + nl + el + kl;
      if (!vil.includes(navn)) continue;
      const start = lokal + 30 + v.getUint16(lokal + 26, true) + v.getUint16(lokal + 28, true);
      const data = by.subarray(start, start + csize);
      ud[navn] = metode === 0 ? data : metode === 8 ? await pakUd(data, "deflate-raw") : null;
    }
    return ud;
  }

  const W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main";
  async function docx(buf) {
    const filer = await unzip(buf, ["word/document.xml", "word/styles.xml"]);
    if (!filer["word/document.xml"]) throw new Error("Kunne ikke finde teksten i Word-filen.");
    const xml = b => new DOMParser().parseFromString(new TextDecoder().decode(b), "application/xml");
    const doc = xml(filer["word/document.xml"]);
    const attr = (e, n) => e && (e.getAttributeNS(W, n) || e.getAttribute("w:" + n));
    const barn = (e, n) => e && [...e.children].find(c => c.localName === n);
    // overskriftstypografier: navn "heading 1-3"/"overskrift 1-3"/"title", eller disposition 0-2
    const overskrift = new Set();
    if (filer["word/styles.xml"]) {
      for (const s of xml(filer["word/styles.xml"]).getElementsByTagNameNS(W, "style")) {
        const navn = (attr(barn(s, "name"), "val") || "").toLowerCase();
        const lvl = attr(barn(barn(s, "pPr"), "outlineLvl"), "val");
        if (/^(heading|overskrift) [1-3]$|^(title|titel)$/.test(navn) || (lvl != null && +lvl <= 2)) overskrift.add(attr(s, "styleId"));
      }
    }
    const tekst = e => {
      let t = "";
      (function gaa(n) {
        for (const c of n.children) {
          const ln = c.localName;
          if (ln === "t") t += c.textContent;
          else if (ln === "tab") t += " ";
          else if (ln === "br" || ln === "cr") t += "\n";
          else if (ln === "del" || ln === "instrText" || ln === "delText" || ln === "pPr" || ln === "rPr") continue;
          else gaa(c);
        }
      })(e);
      return t.trim();
    };
    const dele = [];
    let cur = { titel: "Indledning", tekst: "" };
    (function blokke(e) {
      for (const c of e.children) {
        if (c.localName === "p") {
          const pPr = barn(c, "pPr");
          const stil = attr(barn(pPr, "pStyle"), "val");
          const lvl = attr(barn(pPr, "outlineLvl"), "val");
          const t = tekst(c);
          if (!t) continue;
          if ((stil && overskrift.has(stil)) || /^(heading|overskrift)[1-3]$/i.test(stil || "") || (lvl != null && +lvl <= 2)) {
            if (cur.tekst.trim()) dele.push(cur);
            cur = { titel: t.slice(0, 120), tekst: "" };
          } else cur.tekst += (barn(pPr, "numPr") ? "- " : "") + t + "\n\n";
        } else if (c.localName === "tbl") {
          for (const tr of [...c.children].filter(x => x.localName === "tr"))
            cur.tekst += [...tr.children].filter(x => x.localName === "tc").map(tekst).join(" | ") + "\n";
          cur.tekst += "\n";
        } else if (c.localName === "sdt" || c.localName === "sdtContent" || c.localName === "body") blokke(c);
      }
    })(doc.getElementsByTagNameNS(W, "body")[0] || doc.documentElement);
    if (cur.tekst.trim()) dele.push(cur);
    return dele;
  }

  // ---------------------------------------------------------------- PDF
  const ER_WS = c => c === 32 || c === 10 || c === 13 || c === 9 || c === 12 || c === 0;
  const DELIM = "()<>[]{}/%";
  class Lex {
    constructor(s, p = 0) { this.s = s; this.p = p; }
    skip() {
      const s = this.s;
      for (;;) {
        while (this.p < s.length && ER_WS(s.charCodeAt(this.p))) this.p++;
        if (s[this.p] !== "%") return;
        while (this.p < s.length && s[this.p] !== "\n" && s[this.p] !== "\r") this.p++;
      }
    }
    next() {
      this.skip();
      const s = this.s;
      if (this.p >= s.length) return null;
      const c = s[this.p];
      if (c === "(") return { t: "str", v: this.lit() };
      if (c === "<") {
        if (s[this.p + 1] === "<") { this.p += 2; return { t: "<<" }; }
        let e = s.indexOf(">", this.p);
        if (e < 0) e = s.length;
        const h = s.slice(this.p + 1, e).replace(/[^0-9a-fA-F]/g, "");
        this.p = e + 1;
        let o = "";
        for (let k = 0; k < h.length; k += 2) o += String.fromCharCode(parseInt(h[k] + (h[k + 1] || "0"), 16));
        return { t: "str", v: o };
      }
      if (c === ">") { this.p += s[this.p + 1] === ">" ? 2 : 1; return { t: ">>" }; }
      if (c === "[" || c === "]" || c === "{" || c === "}") { this.p++; return { t: c }; }
      let e = this.p + 1;
      while (e < s.length && !ER_WS(s.charCodeAt(e)) && !DELIM.includes(s[e])) e++;
      const w = s.slice(this.p, e);
      this.p = e;
      if (c === "/") return { t: "name", v: w.slice(1).replace(/#([0-9a-fA-F]{2})/g, (m, x) => String.fromCharCode(parseInt(x, 16))) };
      if (/^[+-]?(\d+\.?\d*|\.\d+)$/.test(w)) return { t: "num", v: parseFloat(w) };
      return { t: "op", v: w };
    }
    lit() {
      const s = this.s;
      let p = this.p + 1, d = 1, o = "";
      while (p < s.length) {
        const c = s[p];
        if (c === "\\") {
          const n = s[p + 1];
          p += 2;
          if (n === "n") o += "\n"; else if (n === "r") o += "\r"; else if (n === "t") o += "\t";
          else if (n === "b") o += "\b"; else if (n === "f") o += "\f";
          else if (n === "\r") { if (s[p] === "\n") p++; }
          else if (n === "\n") { /* linjefortsættelse */ }
          else if (n >= "0" && n <= "7") { let oct = n; while (oct.length < 3 && s[p] >= "0" && s[p] <= "7") oct += s[p++]; o += String.fromCharCode(parseInt(oct, 8) & 255); }
          else if (n !== undefined) o += n;
          continue;
        }
        if (c === "(") d++;
        else if (c === ")" && !--d) break;
        o += c;
        p++;
      }
      this.p = p + 1;
      return o;
    }
  }
  function vaerdi(lex, tok = lex.next(), dybde = 0) {
    if (!tok || dybde > 60) return null;
    if (tok.t === "num") {
      const gem = lex.p, t2 = lex.next();
      if (t2 && t2.t === "num") { const t3 = lex.next(); if (t3 && t3.t === "op" && t3.v === "R") return { ref: tok.v }; }
      lex.p = gem;
      return tok.v;
    }
    if (tok.t === "name") return { name: tok.v };
    if (tok.t === "str") return tok.v;
    if (tok.t === "[") { const a = []; for (;;) { const t = lex.next(); if (!t || t.t === "]") return a; a.push(vaerdi(lex, t, dybde + 1)); } }
    if (tok.t === "<<") {
      const d = {};
      for (;;) { const t = lex.next(); if (!t || t.t === ">>") return d; if (t.t === "name") d[t.v] = vaerdi(lex, undefined, dybde + 1); }
    }
    if (tok.t === "op") return tok.v === "true" ? true : tok.v === "false" ? false : null;
    return null;
  }

  // WinAnsi 0x80-0x9f og glyfnavne fra /Differences (de almindelige, inkl. danske bogstaver)
  const CP1252 = "€\u0081‚ƒ„…†‡ˆ‰Š‹Œ\u008dŽ\u008f\u0090‘’“”•–—˜™š›œ\u009džŸ";
  const winansi = c => c >= 0x80 && c <= 0x9f ? CP1252[c - 0x80] : String.fromCharCode(c);
  const GLYF = { ae: "æ", AE: "Æ", oslash: "ø", Oslash: "Ø", aring: "å", Aring: "Å", space: " ", hyphen: "-", endash: "–", emdash: "—",
    quoteright: "’", quoteleft: "‘", quotedblleft: "“", quotedblright: "”", quotesingle: "'", quotedbl: '"', bullet: "•", section: "§",
    period: ".", comma: ",", colon: ":", semicolon: ";", parenleft: "(", parenright: ")", slash: "/", percent: "%", ampersand: "&",
    adieresis: "ä", odieresis: "ö", udieresis: "ü", eacute: "é", Eacute: "É", fi: "fi", fl: "fl", ff: "ff", ffi: "ffi", ffl: "ffl",
    zero: "0", one: "1", two: "2", three: "3", four: "4", five: "5", six: "6", seven: "7", eight: "8", nine: "9", question: "?", exclam: "!",
    plus: "+", equal: "=", less: "<", greater: ">", bracketleft: "[", bracketright: "]", underscore: "_", asterisk: "*", degree: "°", periodcentered: "·" };
  const glyf = n => GLYF[n] ?? (/^[A-Za-z]$/.test(n) ? n : /^uni([0-9A-F]{4})/.test(n) ? String.fromCharCode(parseInt(n.slice(3, 7), 16)) : "");
  function a85(by) {
    const s = latin1(by).replace(/\s+/g, "").replace(/^<~/, "");
    const slut = s.indexOf("~>");
    const t = slut >= 0 ? s.slice(0, slut) : s;
    const ud = [];
    let grp = [];
    const tom = () => {
      const n = grp.length;
      if (n < 2) { grp = []; return; }
      while (grp.length < 5) grp.push(84);
      let v = 0;
      for (const c of grp) v = v * 85 + c;
      const b = [(v >>> 24) & 255, (v >>> 16) & 255, (v >>> 8) & 255, v & 255];
      ud.push(...b.slice(0, n - 1));
      grp = [];
    };
    for (const ch of t) {
      if (ch === "z" && !grp.length) { ud.push(0, 0, 0, 0); continue; }
      const c = ch.charCodeAt(0) - 33;
      if (c < 0 || c > 84) continue;
      grp.push(c);
      if (grp.length === 5) tom();
    }
    tom();
    return new Uint8Array(ud);
  }
  function ahx(by) {
    const h = latin1(by).replace(/>.*$/s, "").replace(/[^0-9a-fA-F]/g, "");
    const ud = new Uint8Array(Math.ceil(h.length / 2));
    for (let k = 0; k < h.length; k += 2) ud[k / 2] = parseInt(h[k] + (h[k + 1] || "0"), 16);
    return ud;
  }
  const utf16 = s => { let o = ""; for (let k = 0; k + 1 < s.length; k += 2) o += String.fromCharCode((s.charCodeAt(k) << 8) | s.charCodeAt(k + 1)); return o; };

  function cmap(txt) {
    const map = new Map();
    let bytes = 0;
    const cs = /begincodespacerange([\s\S]*?)endcodespacerange/.exec(txt);
    if (cs) { const m = /<([0-9a-fA-F]+)>/.exec(cs[1]); if (m) bytes = m[1].length / 2; }
    const hex = h => parseInt(h, 16);
    const str = h => { let s = ""; for (let k = 0; k < h.length; k += 2) s += String.fromCharCode(hex(h.slice(k, k + 2))); return utf16(s); };
    for (const b of txt.matchAll(/beginbfchar([\s\S]*?)endbfchar/g))
      for (const m of b[1].matchAll(/<([0-9a-fA-F]+)>\s*<([0-9a-fA-F]*)>/g)) { map.set(hex(m[1]), str(m[2])); bytes = bytes || m[1].length / 2; }
    for (const b of txt.matchAll(/beginbfrange([\s\S]*?)endbfrange/g))
      for (const m of b[1].matchAll(/<([0-9a-fA-F]+)>\s*<([0-9a-fA-F]+)>\s*(<[0-9a-fA-F]*>|\[[^\]]*\])/g)) {
        const lo = hex(m[1]), hi = Math.min(hex(m[2]), lo + 65535);
        bytes = bytes || m[1].length / 2;
        if (m[3][0] === "[") { [...m[3].matchAll(/<([0-9a-fA-F]*)>/g)].forEach((x, k) => { if (lo + k <= hi) map.set(lo + k, str(x[1])); }); }
        else {
          const d = m[3].slice(1, -1), base = str(d);
          for (let c = lo; c <= hi; c++) map.set(c, base.slice(0, -1) + String.fromCharCode(base.charCodeAt(base.length - 1) + (c - lo)));
        }
      }
    return { map, bytes: bytes || 1 };
  }

  async function pdf(buf) {
    const by = new Uint8Array(buf);
    const raw = latin1(by);
    if (!raw.startsWith("%PDF")) throw new Error("Filen er ikke en PDF.");
    const objekter = new Map(); // nr -> {s: kildetekst, p: position}
    for (const m of raw.matchAll(/(\d+)\s+\d+\s+obj\b/g)) objekter.set(+m[1], { s: raw, p: m.index + m[0].length });
    const cache = new Map();
    function hent(nr) {
      if (cache.has(nr)) return cache.get(nr);
      const o = objekter.get(nr);
      let r = { v: null };
      if (o) {
        const lex = new Lex(o.s, o.p);
        const v = vaerdi(lex);
        r = { v };
        if (o.s === raw && v && typeof v === "object" && !Array.isArray(v) && !("ref" in v) && !("name" in v)) {
          const gem = lex.p, t = lex.next();
          if (t && t.t === "op" && t.v === "stream") {
            let start = lex.p;
            if (raw[start] === "\r") start++;
            if (raw[start] === "\n") start++;
            let slut = typeof v.Length === "number" && raw.startsWith("endstream", skipWs(start + v.Length)) ? start + v.Length : raw.indexOf("endstream", start);
            if (slut < 0) slut = raw.length;
            r.stream = [start, slut];
          } else lex.p = gem;
        }
      }
      cache.set(nr, r);
      return r;
    }
    const skipWs = p => { while (p < raw.length && ER_WS(raw.charCodeAt(p))) p++; return p; };
    const los = (v, n = 0) => (v && typeof v === "object" && "ref" in v && n < 20 ? los(hent(v.ref).v, n + 1) : v);
    const navn = v => (los(v) || {}).name;
    async function stroem(nr) {
      const o = hent(nr);
      if (!o.stream) return null;
      const data = by.subarray(o.stream[0], o.stream[1]);
      const f = los(o.v.Filter);
      const filtre = (Array.isArray(f) ? f : f ? [f] : []).map(x => (los(x) || {}).name);
      let d = data;
      for (const f of filtre) {
        if (!d) return null;
        if (f === "FlateDecode" || f === "Fl") d = await inflate(d);
        else if (f === "ASCII85Decode" || f === "A85") d = a85(d);
        else if (f === "ASCIIHexDecode" || f === "AHx") d = ahx(d);
        else return null; // billeder o.l.
      }
      return d;
    }
    // objektstrømme (komprimerede objekter, fx skrifttyper)
    for (const nr of [...objekter.keys()]) {
      const o = hent(nr);
      if (!o.stream || navn(o.v.Type) !== "ObjStm") continue;
      const data = await stroem(nr);
      if (!data) continue;
      const s = latin1(data), first = +los(o.v.First) || 0, n = +los(o.v.N) || 0;
      const hoved = s.slice(0, first).trim().split(/\s+/).map(Number);
      for (let k = 0; k < n; k++) if (!objekter.has(hoved[2 * k])) objekter.set(hoved[2 * k], { s, p: first + hoved[2 * k + 1] });
    }
    // rod og kryptering: trailer-ordbøger og xref-strømme
    let rod = null, krypteret = false;
    for (const m of raw.matchAll(/trailer\s*<</g)) { const d = vaerdi(new Lex(raw, m.index + 7)) || {}; if (d.Root) rod = d.Root; if (d.Encrypt) krypteret = true; }
    for (const nr of objekter.keys()) {
      const v = hent(nr).v;
      if (v && navn(v.Type) === "XRef") { if (v.Root) rod = v.Root; if (v.Encrypt) krypteret = true; }
    }
    if (krypteret) throw new Error("PDF'en er krypteret eller beskyttet og kan ikke læses. Brug Word-filen eller indsæt teksten.");
    const sider = [];
    (function gaa(node, arv, d) {
      const n = los(node);
      if (!n || typeof n !== "object" || d > 40) return;
      const res = n.Resources ?? arv;
      if (navn(n.Type) === "Pages" || Array.isArray(los(n.Kids))) for (const k of los(n.Kids) || []) gaa(k, res, d + 1);
      else if (navn(n.Type) === "Page" || n.Contents) sider.push({ n, res });
    })(rod ? (los(rod) || {}).Pages : null, null, 0);
    if (!sider.length) for (const nr of objekter.keys()) { const v = hent(nr).v; if (v && navn(v.Type) === "Page") sider.push({ n: v, res: v.Resources }); }

    const fonte = new Map();
    async function font(ref) {
      const key = ref && "ref" in ref ? ref.ref : null;
      if (key != null && fonte.has(key)) return fonte.get(key);
      const f = los(ref) || {};
      const type0 = navn(f.Subtype) === "Type0";
      let info = { map: null, bytes: type0 ? 2 : 1, diff: null };
      if (f.ToUnicode && "ref" in f.ToUnicode) {
        const d = await stroem(f.ToUnicode.ref);
        if (d) { const c = cmap(latin1(d)); info = { map: c.map, bytes: type0 ? (c.bytes || 2) : 1, diff: null }; }
      }
      const enc = los(f.Encoding);
      if (!info.map && enc && Array.isArray(los(enc.Differences))) {
        info.diff = new Map();
        let kode = 0;
        for (const x of los(enc.Differences)) { if (typeof x === "number") kode = x; else if (x && x.name) info.diff.set(kode++, glyf(x.name)); }
      }
      if (key != null) fonte.set(key, info);
      return info;
    }
    const afkod = (s, f) => {
      let o = "";
      if (f.bytes === 2) { for (let k = 0; k + 1 < s.length; k += 2) { const c = (s.charCodeAt(k) << 8) | s.charCodeAt(k + 1); o += f.map ? (f.map.get(c) ?? "") : ""; } return o; }
      for (let k = 0; k < s.length; k++) { const c = s.charCodeAt(k); o += f.map?.get(c) ?? f.diff?.get(c) ?? winansi(c); }
      return o;
    };

    const ud = [];
    for (const { n, res } of sider) {
      const indhold = los(n.Contents);
      const refs = Array.isArray(indhold) ? indhold : indhold ? [n.Contents] : [];
      let s = "";
      for (const r of refs) { if (r && "ref" in r) { const d = await stroem(r.ref); if (d) s += latin1(d) + "\n"; } }
      const fontDict = los((los(res) || {}).Font) || {};
      let t = "", f = { map: null, bytes: 1, diff: null }, y = null, stak = [];
      const lex = new Lex(s);
      const nl = () => { if (t && !t.endsWith("\n")) t += "\n"; };
      const mellem = () => { if (t && !/[\s]$/.test(t)) t += " "; };
      for (let tok = lex.next(), i = 0; tok && i < 2e6; tok = lex.next(), i++) {
        if (tok.t !== "op") {
          if (tok.t === "[") { const a = []; for (let x = lex.next(); x && x.t !== "]"; x = lex.next()) a.push(x.t === "str" || x.t === "num" ? x.v : null); stak.push(a); }
          else if (tok.t === "<<") { lex.p--; lex.p--; vaerdi(lex); stak.push(null); }
          else stak.push(tok.v);
          continue;
        }
        const op = tok.v;
        if (op === "Tf") f = await font(fontDict[(stak[stak.length - 2] || "")]);
        else if (op === "Tj") t += afkod(String(stak[stak.length - 1] ?? ""), f);
        else if (op === "'" || op === '"') { nl(); t += afkod(String(stak[stak.length - 1] ?? ""), f); }
        else if (op === "TJ") {
          for (const x of stak[stak.length - 1] || []) {
            if (typeof x === "string") t += afkod(x, f);
            else if (typeof x === "number" && x < -200) mellem();
          }
        } else if (op === "Td" || op === "TD") {
          const ty = +stak[stak.length - 1] || 0, tx = +stak[stak.length - 2] || 0;
          if (Math.abs(ty) > .01) nl(); else if (tx) mellem();
        } else if (op === "T*") nl();
        else if (op === "Tm") {
          const ny = +stak[stak.length - 1] || 0;
          if (y != null && Math.abs(ny - y) > 1) nl(); else mellem();
          y = ny;
        } else if (op === "ET") mellem();
        else if (op === "BI") { const e = s.slice(lex.p).search(/\sEI(\s|$)/); lex.p = e < 0 ? s.length : lex.p + e + 3; }
        stak = [];
      }
      ud.push(t);
    }
    return ud;
  }

  return { docx, pdf, bytesFra };
})();
