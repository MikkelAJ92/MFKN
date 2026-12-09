/* Eksport af en samtale fra "Spørg med dokument" til Word (.docx), Markdown (.md) eller udklipsholderen.
   Siden gemmer ikke samtaler, så eksporten er brugerens kopi. Word-filen bygges her uden eksterne biblioteker:
   en lille zip-skriver (uden komprimering) og WordprocessingML med overskrifter, lister, fed skrift og links.
   Som artifact gemmes filen via capability "downloads"; lokalt (zip/server) via et almindeligt download-link.
   Kræver app.js (IX, afg, pl, afgIdx, plIdx, bestIdx) og spoerg.js (findBestemmelse, tidDK, grundlagTekst). */
"use strict";

const Eksport = (() => {
  const AFG_URL = id => `https://mfkn.naevneneshus.dk/afgoerelse/${id}`;

  // ---------------------------------------------------------------- samtalen som neutral model
  // segment: {t: tekst, b: fed, url: link}
  function segmenter(tekst, st) {
    const ud = [];
    const re = /\{(afg|pl|best):([^{}\n]{1,200})\}|\*\*([^*\n]+)\*\*/g;
    let sidst = 0;
    for (const m of tekst.matchAll(re)) {
      if (m.index > sidst) ud.push({ t: tekst.slice(sidst, m.index) });
      sidst = m.index + m[0].length;
      if (m[3]) { ud.push({ t: m[3], b: true }); continue; }
      const typ = m[1], id = m[2].trim();
      const usete = (typ === "afg" || typ === "pl") && !st.set.has(id) ? " (ikke slået op)" : "";
      if (typ === "afg" && afgIdx.has(id)) {
        const a = afg(afgIdx.get(id));
        ud.push({ t: a.jnr.split(",")[0].trim() || a.titel.slice(0, 40), url: AFG_URL(id) });
        if (usete) ud.push({ t: usete });
      } else if (typ === "pl" && plIdx.has(id)) {
        ud.push({ t: `»${pl(plIdx.get(id)).titel}«` + usete });
      } else if (typ === "best") {
        const b = bestIdx.has(id.toLowerCase()) ? bestIdx.get(id.toLowerCase()) : findBestemmelse(id);
        ud.push({ t: b >= 0 ? IX.best[b][1] : id });
      } else ud.push({ t: `[ukendt henvisning: ${id.slice(0, 40)}]` });
    }
    if (sidst < tekst.length) ud.push({ t: tekst.slice(sidst) });
    return ud;
  }
  // blok: {type: "h"|"p"|"li"|"ol", nr, seg}
  function blokke(tekst, st) {
    const ud = [];
    let nr = 0;
    for (const raa of String(tekst || "").split("\n")) {
      const l = raa.trimEnd();
      let m;
      if (!l.trim()) { nr = 0; continue; }
      if ((m = l.match(/^#{1,4}\s+(.*)/))) { nr = 0; ud.push({ type: "h", seg: segmenter(m[1].replace(/\*\*/g, ""), st) }); continue; }
      if ((m = l.match(/^\s*\d+[.)]\s+(.*)/))) { ud.push({ type: "ol", nr: ++nr, seg: segmenter(m[1], st) }); continue; }
      if ((m = l.match(/^\s*[-*•]\s+(.*)/))) { ud.push({ type: "li", seg: segmenter(m[1], st) }); continue; }
      nr = 0;
      ud.push({ type: "p", seg: segmenter(l, st) });
    }
    return ud;
  }
  function kilder(ture) {
    const pls = [], afgs = [];
    for (const t of ture) for (const m of String(t.tekst || "").matchAll(/\{(afg|pl):([^{}\n]+)\}/g)) {
      const id = m[2].trim();
      if (m[1] === "pl" && plIdx.has(id) && !pls.includes(plIdx.get(id))) pls.push(plIdx.get(id));
      if (m[1] === "afg" && afgIdx.has(id) && !afgs.includes(afgIdx.get(id))) afgs.push(afgIdx.get(id));
    }
    afgs.sort((a, b) => (IX.afg[b][2] || "").localeCompare(IX.afg[a][2] || ""));
    return {
      pl: pls.map(j => { const p = pl(j); return { titel: p.titel, info: [STYRKE[p.styrke], `${p.antal} afgørelser`, [p.fra, p.til].filter(Boolean).map(datoDK).join("–")].filter(Boolean).join(" · ") }; }),
      afg: afgs.map(i => { const a = afg(i); return { jnr: a.jnr, dato: a.dato, titel: a.titel, url: AFG_URL(a.id) }; }),
    };
  }
  function model(sp) {
    const ture = [];
    for (let n = 0; n < sp.samtale.length; n++) {
      const t = sp.samtale[n];
      if (t.rolle !== "bruger") continue;
      const s = sp.samtale[n + 1];
      if (!s || !s.faerdig || !s.tekst) continue;
      ture.push({ spm: t.tekst, svar: s, tid: s.tid });
    }
    return {
      titel: "MFKN-praksis – Spørg med dokument",
      eksporteret: new Date(),
      dokument: sp.doc ? `${sp.doc.navn} (${sp.doc.type}, ${antalDele(sp.doc)})`
        : sp.gemtDok ? `${sp.gemtDok.navn} (${[sp.gemtDok.type, sp.gemtDok.dele].filter(Boolean).join(", ")}; genåbnet fra historikken)` : "Intet dokument – kun spørgsmål",
      grundlag: grundlagTekst(),
      ture: ture.map(t => ({ spm: t.spm, tid: t.tid, note: t.svar.note || "", blokke: blokke(t.svar.tekst, sp) })),
      kilder: kilder(ture.map(t => t.svar)),
    };
  }
  const FORBEHOLD = "Svarene er lavet af Claude ud fra maskinlavede praksislinjer og et udtræk af nævnets afgørelser. " +
    "De er et researchværktøj, ikke juridisk rådgivning – læs altid selve afgørelserne.";

  // ---------------------------------------------------------------- Markdown
  const mdEsc = s => s.replace(/([\\`*_[\]<>])/g, "\\$1");
  const mdSeg = seg => seg.map(s => s.url ? `[${mdEsc(s.t)}](${s.url})` : s.b ? `**${mdEsc(s.t)}**` : mdEsc(s.t)).join("");
  function markdown(m) {
    const L = [`# ${m.titel}`, "", `Eksporteret ${tidDK(m.eksporteret)}  `, `Dokument: ${mdEsc(m.dokument)}  `,
      `Datagrundlag: ${m.grundlag}`, ""];
    m.ture.forEach((t, n) => {
      L.push(`## Spørgsmål ${n + 1}`, "", ...t.spm.split("\n").map(l => `> ${mdEsc(l)}`), "", `### Svar`, "");
      let forrige = null;
      for (const b of t.blokke) {
        if (b.type === "h") L.push("", `#### ${mdSeg(b.seg)}`, "");
        else if (b.type === "li") L.push(...(forrige === "ol" ? [""] : []), `- ${mdSeg(b.seg)}`);
        else if (b.type === "ol") L.push(...(forrige === "li" ? [""] : []), `${b.nr}. ${mdSeg(b.seg)}`);
        else { if (forrige && forrige !== "p" && forrige !== "h") L.push(""); L.push(mdSeg(b.seg), ""); }
        forrige = b.type;
      }
      L.push("", `*Besvaret ${t.tid ? tidDK(t.tid) : "ukendt tidspunkt"}${t.note ? ` · ${t.note}` : ""}*`, "");
    });
    if (m.kilder.pl.length || m.kilder.afg.length) {
      L.push("## Kilder i svarene", "");
      if (m.kilder.pl.length) L.push("### Praksislinjer", "", ...m.kilder.pl.map(p => `- ${mdEsc(p.titel)} (${p.info})`), "");
      if (m.kilder.afg.length) L.push("### Afgørelser", "", ...m.kilder.afg.map(a => `- [${mdEsc(a.jnr)}](${a.url}) · ${datoDK(a.dato)} · ${mdEsc(a.titel)}`), "");
    }
    L.push("---", "", `*${FORBEHOLD}*`, "");
    return L.join("\n").replace(/\n{3,}/g, "\n\n");
  }

  // ---------------------------------------------------------------- Word (.docx)
  const xEsc = s => String(s).replace(/[\u0000-\u0008\u000b\u000c\u000e-\u001f￾￿]/g, "")
    .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");
  function docxXml(m) {
    const rels = [];
    const run = (t, rpr = "") => `<w:r>${rpr ? `<w:rPr>${rpr}</w:rPr>` : ""}<w:t xml:space="preserve">${xEsc(t)}</w:t></w:r>`;
    const seg = sg => sg.map(s => {
      if (s.url) { rels.push(s.url); return `<w:hyperlink r:id="rIdL${rels.length}" w:history="1">${run(s.t, '<w:rStyle w:val="Hyperlink"/>')}</w:hyperlink>`; }
      return run(s.t, s.b ? "<w:b/>" : "");
    }).join("");
    const p = (indhold, stil, ppr = "") => `<w:p><w:pPr>${stil ? `<w:pStyle w:val="${stil}"/>` : ""}${ppr}</w:pPr>${indhold}</w:p>`;
    const liste = (mark, sg) => p(run(mark + "\t") + seg(sg), "Liste", "");
    const B = [p(run(m.titel), "Title"),
      p(run(`Eksporteret ${tidDK(m.eksporteret)}`), "Meta"), p(run(`Dokument: ${m.dokument}`), "Meta"),
      p(run(`Datagrundlag: ${m.grundlag}`), "Meta")];
    m.ture.forEach((t, n) => {
      B.push(p(run(`Spørgsmål ${n + 1}`), "Heading1"));
      for (const l of t.spm.split("\n")) if (l.trim()) B.push(p(run(l), "Spoergsmaal"));
      B.push(p(run("Svar"), "Heading2"));
      for (const b of t.blokke) {
        if (b.type === "h") B.push(p(seg(b.seg), "Heading3"));
        else if (b.type === "li") B.push(liste("•", b.seg));
        else if (b.type === "ol") B.push(liste(`${b.nr}.`, b.seg));
        else B.push(p(seg(b.seg)));
      }
      B.push(p(run(`Besvaret ${t.tid ? tidDK(t.tid) : "ukendt tidspunkt"}${t.note ? ` · ${t.note}` : ""}`), "Meta"));
    });
    if (m.kilder.pl.length || m.kilder.afg.length) {
      B.push(p(run("Kilder i svarene"), "Heading1"));
      if (m.kilder.pl.length) {
        B.push(p(run("Praksislinjer"), "Heading2"));
        for (const x of m.kilder.pl) B.push(liste("•", [{ t: x.titel }, { t: ` (${x.info})` }]));
      }
      if (m.kilder.afg.length) {
        B.push(p(run("Afgørelser"), "Heading2"));
        for (const a of m.kilder.afg) B.push(liste("•", [{ t: a.jnr, url: a.url }, { t: ` · ${datoDK(a.dato)} · ${a.titel}` }]));
      }
    }
    B.push(p(run(FORBEHOLD), "Meta", '<w:spacing w:before="360"/>'));
    const ns = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"';
    const document = `<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n<w:document ${ns}><w:body>${B.join("")}` +
      `<w:sectPr><w:pgSz w:w="11906" w:h="16838"/><w:pgMar w:top="1418" w:right="1418" w:bottom="1418" w:left="1418" w:header="709" w:footer="709" w:gutter="0"/></w:sectPr></w:body></w:document>`;
    const docRels = `<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">` +
      `<Relationship Id="rIdStyles" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>` +
      rels.map((u, i) => `<Relationship Id="rIdL${i + 1}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/hyperlink" Target="${xEsc(u)}" TargetMode="External"/>`).join("") +
      `</Relationships>`;
    return { document, docRels };
  }
  const STYLES = (() => {
    const stil = (id, navn, ppr, rpr, basis = "Normal") => `<w:style w:type="paragraph" w:styleId="${id}"><w:name w:val="${navn}"/>` +
      `<w:basedOn w:val="${basis}"/><w:next w:val="Normal"/><w:qFormat/><w:pPr>${ppr}</w:pPr><w:rPr>${rpr}</w:rPr></w:style>`;
    return `<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n<w:styles xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">` +
      `<w:docDefaults><w:rPrDefault><w:rPr><w:rFonts w:ascii="Calibri" w:hAnsi="Calibri" w:cs="Calibri" w:eastAsia="Calibri"/><w:sz w:val="22"/><w:szCs w:val="22"/><w:lang w:val="da-DK"/></w:rPr></w:rPrDefault>` +
      `<w:pPrDefault><w:pPr><w:spacing w:after="120" w:line="276" w:lineRule="auto"/></w:pPr></w:pPrDefault></w:docDefaults>` +
      `<w:style w:type="paragraph" w:default="1" w:styleId="Normal"><w:name w:val="Normal"/><w:qFormat/></w:style>` +
      stil("Title", "Title", '<w:spacing w:after="200"/>', '<w:b/><w:color w:val="1F3B57"/><w:sz w:val="40"/><w:szCs w:val="40"/>') +
      stil("Heading1", "heading 1", '<w:keepNext/><w:spacing w:before="360" w:after="120"/><w:outlineLvl w:val="0"/>', '<w:b/><w:color w:val="1F3B57"/><w:sz w:val="30"/><w:szCs w:val="30"/>') +
      stil("Heading2", "heading 2", '<w:keepNext/><w:spacing w:before="240" w:after="80"/><w:outlineLvl w:val="1"/>', '<w:b/><w:color w:val="1F3B57"/><w:sz w:val="25"/><w:szCs w:val="25"/>') +
      stil("Heading3", "heading 3", '<w:keepNext/><w:spacing w:before="200" w:after="60"/><w:outlineLvl w:val="2"/>', '<w:b/><w:sz w:val="23"/><w:szCs w:val="23"/>') +
      stil("Meta", "Meta", '<w:spacing w:after="40"/>', '<w:color w:val="5A6470"/><w:sz w:val="19"/><w:szCs w:val="19"/>') +
      stil("Spoergsmaal", "Spørgsmål", '<w:pBdr><w:left w:val="single" w:sz="18" w:space="8" w:color="9DB4CC"/></w:pBdr><w:ind w:left="240"/>', '<w:i/>') +
      stil("Liste", "Listeafsnit", '<w:tabs><w:tab w:val="left" w:pos="360"/></w:tabs><w:spacing w:after="60"/><w:ind w:left="360" w:hanging="360"/>', "") +
      `<w:style w:type="character" w:styleId="Hyperlink"><w:name w:val="Hyperlink"/><w:rPr><w:color w:val="1F5FA8"/><w:u w:val="single"/></w:rPr></w:style>` +
      `</w:styles>`;
  })();
  function docx(m) {
    const { document, docRels } = docxXml(m);
    const iso = m.eksporteret.toISOString().replace(/\.\d+Z$/, "Z");
    return zip([
      ["[Content_Types].xml", `<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">` +
        `<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/>` +
        `<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>` +
        `<Override PartName="/word/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml"/>` +
        `<Override PartName="/docProps/core.xml" ContentType="application/vnd.openxmlformats-package.core-properties+xml"/></Types>`],
      ["_rels/.rels", `<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">` +
        `<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>` +
        `<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/package/2006/relationships/metadata/core-properties" Target="docProps/core.xml"/></Relationships>`],
      ["docProps/core.xml", `<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties" ` +
        `xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:dcterms="http://purl.org/dc/terms/" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">` +
        `<dc:title>${xEsc(m.titel)}</dc:title><dc:creator>MFKN-praksis</dc:creator>` +
        `<dcterms:created xsi:type="dcterms:W3CDTF">${iso}</dcterms:created></cp:coreProperties>`],
      ["word/document.xml", document],
      ["word/_rels/document.xml.rels", docRels],
      ["word/styles.xml", STYLES],
    ], m.eksporteret);
  }

  // ---------------------------------------------------------------- zip (kun "stored", ingen komprimering)
  const CRC = (() => { const t = new Uint32Array(256); for (let n = 0; n < 256; n++) { let c = n; for (let k = 0; k < 8; k++) c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1; t[n] = c >>> 0; } return t; })();
  const crc32 = b => { let c = 0xffffffff; for (let i = 0; i < b.length; i++) c = CRC[(c ^ b[i]) & 255] ^ (c >>> 8); return (c ^ 0xffffffff) >>> 0; };
  function zip(filer, dato) {
    const enc = new TextEncoder(), dele = [], central = [];
    const tid = ((dato.getHours() << 11) | (dato.getMinutes() << 5) | (dato.getSeconds() >> 1)) & 0xffff;
    const dag = (((dato.getFullYear() - 1980) << 9) | ((dato.getMonth() + 1) << 5) | dato.getDate()) & 0xffff;
    let off = 0;
    for (const [navn, indhold] of filer) {
      const n = enc.encode(navn), d = enc.encode(indhold), crc = crc32(d);
      const lh = new DataView(new ArrayBuffer(30));
      [[0, 0x04034b50, 4], [4, 20, 2], [6, 0x0800, 2], [8, 0, 2], [10, tid, 2], [12, dag, 2], [14, crc, 4], [18, d.length, 4], [22, d.length, 4], [26, n.length, 2], [28, 0, 2]]
        .forEach(([o, v, s]) => s === 4 ? lh.setUint32(o, v, true) : lh.setUint16(o, v, true));
      const ch = new DataView(new ArrayBuffer(46));
      [[0, 0x02014b50, 4], [4, 20, 2], [6, 20, 2], [8, 0x0800, 2], [10, 0, 2], [12, tid, 2], [14, dag, 2], [16, crc, 4], [20, d.length, 4], [24, d.length, 4],
       [28, n.length, 2], [30, 0, 2], [32, 0, 2], [34, 0, 2], [36, 0, 2], [38, 0, 4], [42, off, 4]]
        .forEach(([o, v, s]) => s === 4 ? ch.setUint32(o, v, true) : ch.setUint16(o, v, true));
      dele.push(new Uint8Array(lh.buffer), n, d);
      central.push(new Uint8Array(ch.buffer), n);
      off += 30 + n.length + d.length;
    }
    const cs = central.reduce((s, x) => s + x.length, 0);
    const slut = new DataView(new ArrayBuffer(22));
    [[0, 0x06054b50, 4], [4, 0, 2], [6, 0, 2], [8, filer.length, 2], [10, filer.length, 2], [12, cs, 4], [16, off, 4], [20, 0, 2]]
      .forEach(([o, v, s]) => s === 4 ? slut.setUint32(o, v, true) : slut.setUint16(o, v, true));
    return new Blob([...dele, ...central, new Uint8Array(slut.buffer)], { type: "application/vnd.openxmlformats-officedocument.wordprocessingml.document" });
  }

  // ---------------------------------------------------------------- gemning
  const iArtifact = !!(window.claude && typeof window.claude.use === "function");
  const DOWNLOADS = iArtifact ? window.claude.use("downloads").catch(() => null) : Promise.resolve(null);
  const DL_FEJL = { declined: "Du afviste at gemme filen.", rate_limited: "Der er allerede en gem-dialog åben. Prøv igen om lidt.",
    host_unavailable: "Denne app kan ikke gemme filer. Åbn siden i en browser eller på en computer, eller brug Kopiér.",
    too_large: "Filen er for stor." };
  const filnavn = (d, ext) => `MFKN-spoerg-${d.getFullYear()}-${pad2(d.getMonth() + 1)}-${pad2(d.getDate())}-${pad2(d.getHours())}${pad2(d.getMinutes())}.${ext}`;
  async function gem(navn, data) {
    if (iArtifact) {
      const dl = await DOWNLOADS;
      if (!dl) throw new Error("Filgemning er ikke tilgængelig i denne visning. Brug Kopiér i stedet.");
      try { await dl.save({ filename: navn, data }); return "Gemt."; }
      catch (e) { throw new Error(DL_FEJL[e && e.code] || "Filen kunne ikke gemmes. Brug Kopiér i stedet."); }
    }
    const url = URL.createObjectURL(data instanceof Blob ? data : new Blob([data], { type: "text/markdown;charset=utf-8" }));
    const a = el("a", { href: url, download: navn });
    document.body.append(a); a.click(); a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 10000);
    return "Gemt.";
  }

  // ---------------------------------------------------------------- knapper
  function knapper(sp) {
    const status = el("span", { class: "meta", role: "status" });
    const vis = t => { status.textContent = t; };
    const koer = async fn => {
      const m = model(sp);
      if (!m.ture.length) return vis("Der er ingen færdige svar at eksportere endnu.");
      vis("Gemmer …");
      try { vis(await fn(m)); } catch (e) { vis(String(e.message || e)); }
    };
    const word = el("button", { class: "knap", type: "button", onclick: () => koer(m => gem(filnavn(m.eksporteret, "docx"), docx(m))) }, "Word");
    const md = el("button", { class: "knap", type: "button", onclick: () => koer(m => gem(filnavn(m.eksporteret, "md"), markdown(m))) }, "Markdown");
    const kopi = el("button", { class: "knap", type: "button", onclick: () => koer(async m => {
      try { await navigator.clipboard.writeText(markdown(m)); return "Kopieret som tekst (Markdown)."; }
      catch { throw new Error("Kunne ikke kopiere. Brug Word eller Markdown."); }
    }) }, "Kopiér");
    if (iArtifact) DOWNLOADS.then(dl => { if (!dl) { word.remove(); md.remove(); } });
    return el("div", { class: "eksportbar" }, el("strong", {}, "Gem samtalen:"), word, md, kopi, status);
  }

  return { model, markdown, docx, knapper, _zip: zip, _crc32: crc32 };
})();
