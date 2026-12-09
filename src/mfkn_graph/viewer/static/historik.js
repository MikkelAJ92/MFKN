/* Historik pr. bruger for "Spørg med dokument": hver samtale gemmes som ét dokument i brugerens private område
   i artifactets database (capability db + user: data/users/<id>/<samtale-id>). Kun brugeren selv kan læse det –
   heller ikke sidens ejer. Selve det uploadede dokument gemmes aldrig, kun dets navn.
   Uden db/user (lokal visning, logget ud, kun læseadgang) er historikken slået fra, og siden virker som før. */
"use strict";

const Historik = (() => {
  const iArtifact = !!(window.claude && typeof window.claude.use === "function");
  const MAKS = 240000; // et dokument må højst fylde 256 KiB
  const LS = "mfkn.historik.til";
  const H = { status: "starter", id: null, db: null, liste: [], lyttere: new Set(), skriver: Promise.resolve(), fejl: "" };
  const giv = () => H.lyttere.forEach(f => { try { f(H); } catch (e) { console.error(e); } });

  // Brugerens eget valg om at gemme (bekvemmelighed i browseren; standard: til)
  let slaaetTil = true;
  try { slaaetTil = localStorage.getItem(LS) !== "fra"; } catch { /* ingen localStorage */ }
  function saetTil(v) { slaaetTil = !!v; try { localStorage.setItem(LS, v ? "til" : "fra"); } catch { /* ignoreres */ } giv(); }

  const klar = (async () => {
    if (!iArtifact) { H.status = "fra"; return null; }
    try {
      const [db, user] = await Promise.all([window.claude.use("db"), window.claude.use("user")]);
      const id = user ? await user.id() : null;
      if (!db || !id) { H.status = "fra"; giv(); return null; }
      let maa = null;
      try { maa = typeof user.can === "function" ? await user.can("data.write") : null; } catch { maa = null; }
      H.db = db; H.id = id;
      H.status = maa === false ? "laes" : "henter";
      lyt();
      giv();
      return H;
    } catch (e) { H.status = "fra"; giv(); return null; }
  })();

  function samling() { return H.db.collection("data/users/" + H.id); }
  function lyt() {
    const timer = setTimeout(() => { if (H.status === "henter") { H.fejl = "Historikken kan ikke hentes lige nu."; giv(); } }, 10000);
    samling().orderBy("opdateret", "desc").limit(100).onSnapshot(snap => {
      H.liste = snap.docs.filter(d => d.exists && d.data().type === "samtale").map(d => ({ id: d.id, ...d.data() }));
      if (!snap.metadata.fromCache) { clearTimeout(timer); H.fejl = ""; if (H.status === "henter") H.status = "klar"; }
      giv();
    }, e => {
      clearTimeout(timer);
      H.fejl = e && e.code === "revoked" ? "Historikken er ikke længere tilgængelig i denne visning." : "Historikken kunne ikke hentes.";
      if (H.status === "henter") H.status = "klar";
      giv();
    });
  }

  // ---------------------------------------------------------------- (de)serialisering
  function tilDok(sp) {
    const ture = [];
    for (const t of sp.samtale) {
      if (t.rolle === "bruger") ture.push({ rolle: "bruger", tekst: String(t.tekst || "") });
      else if (t.faerdig && t.tekst) ture.push({ rolle: "claude", tekst: t.tekst, tid: t.tid ? t.tid.toISOString() : null,
        note: t.note || "", trin: (t.trin || []).slice(0, 40).map(String) });
    }
    while (ture.length && ture[ture.length - 1].rolle === "bruger") ture.pop(); // ubesvaret spørgsmål gemmes ikke
    const foerste = ture.find(t => t.rolle === "bruger");
    const dok = {
      type: "samtale", version: 1,
      titel: foerste ? foerste.tekst.replace(/\s+/g, " ").slice(0, 140) : "Samtale",
      oprettet: sp.oprettet || new Date().toISOString(), opdateret: new Date().toISOString(),
      dokument: sp.doc ? { navn: String(sp.doc.navn || ""), type: String(sp.doc.type || ""), dele: antalDele(sp.doc) } : null,
      grundlag: grundlagTekst(), set: [...sp.set].slice(0, 2000), ture,
    };
    // for stort: drop opslagstrin, derefter de ældste ture (aldrig den sidste)
    if (JSON.stringify(dok).length > MAKS) dok.ture.forEach(t => { delete t.trin; });
    let afkortet = false;
    while (JSON.stringify(dok).length > MAKS && dok.ture.length > 2) { dok.ture.splice(0, 2); afkortet = true; }
    if (afkortet) dok.afkortet = true;
    return dok;
  }
  function fraDok(d) {
    return {
      samtale: (d.ture || []).map(t => t.rolle === "bruger" ? { rolle: "bruger", tekst: String(t.tekst || "") }
        : { rolle: "claude", tekst: String(t.tekst || ""), faerdig: true, tid: t.tid ? new Date(t.tid) : null, note: String(t.note || ""),
            trin: Array.isArray(t.trin) ? t.trin.map(String) : [] }),
      set: new Set(Array.isArray(d.set) ? d.set.map(String) : []),
      oprettet: typeof d.oprettet === "string" ? d.oprettet : null,
      dokument: d.dokument && typeof d.dokument === "object" ? d.dokument : null,
      afkortet: !!d.afkortet,
    };
  }

  // ---------------------------------------------------------------- skriv (én ad gangen)
  function gem(sp) {
    if (!H.db || !slaaetTil || H.status === "laes") return Promise.resolve(false);
    const dok = tilDok(sp);
    if (!dok.ture.length) return Promise.resolve(false);
    if (!sp.samtaleId) sp.samtaleId = "s" + Date.now().toString(36) + Math.random().toString(36).slice(2, 7);
    if (!sp.oprettet) sp.oprettet = dok.oprettet;
    const id = sp.samtaleId;
    H.skriver = H.skriver.then(async () => {
      try { await samling().doc(id).set(dok); H.fejl = ""; giv(); return true; }
      catch (e) {
        if (e && e.code === "unavailable") {
          await new Promise(r => setTimeout(r, 800 + Math.random() * 1200));
          try { await samling().doc(id).set(dok); H.fejl = ""; giv(); return true; } catch (e2) { e = e2; }
        }
        H.fejl = e && e.code === "invalid_argument" ? "Din adgang til siden tillader ikke at gemme historik."
          : e && e.code === "quota_exceeded" ? "Historikken er fuld. Slet nogle gamle samtaler." : "Samtalen kunne ikke gemmes i historikken.";
        if (e && e.code === "invalid_argument") H.status = "laes";
        giv();
        return false;
      }
    });
    return H.skriver;
  }
  function slet(id) {
    if (!H.db) return Promise.resolve();
    H.skriver = H.skriver.then(() => samling().doc(id).delete().catch(() => { H.fejl = "Samtalen kunne ikke slettes."; giv(); }));
    return H.skriver;
  }
  async function hent(id) {
    const lokal = H.liste.find(x => x.id === id);
    if (lokal) return fraDok(lokal);
    const s = await samling().doc(id).get();
    return s.exists ? fraDok(s.data()) : null;
  }

  return { H, klar, gem, slet, hent, fraDok, tilDok, lyt: f => { H.lyttere.add(f); return () => H.lyttere.delete(f); },
           get slaaetTil() { return slaaetTil; }, saetTil };
})();
