// Neo4j-skema for MFKN-grafen (DESIGN §7). Alle statements er idempotente (IF NOT EXISTS)
// og adskilt af semikolon. Kommentarer maa ikke indeholde semikolon.

// --- Unikke nøgler (giver samtidig et indeks pr. label) ---
CREATE CONSTRAINT afg_id IF NOT EXISTS FOR (n:Afgoerelse) REQUIRE n.id IS UNIQUE;
CREATE CONSTRAINT lovomraade_id IF NOT EXISTS FOR (n:Lovomraade) REQUIRE n.id IS UNIQUE;
CREATE CONSTRAINT retsakt_key IF NOT EXISTS FOR (n:Retsakt) REQUIRE n.key IS UNIQUE;
CREATE CONSTRAINT udgave_key IF NOT EXISTS FOR (n:RetsaktUdgave) REQUIRE n.key IS UNIQUE;
CREATE CONSTRAINT bestemmelse_key IF NOT EXISTS FOR (n:Bestemmelse) REQUIRE n.key IS UNIQUE;
CREATE CONSTRAINT myndighed_key IF NOT EXISTS FOR (n:Myndighed) REQUIRE n.key IS UNIQUE;
CREATE CONSTRAINT kommune_navn IF NOT EXISTS FOR (n:Kommune) REQUIRE n.navn IS UNIQUE;
CREATE CONSTRAINT udfald_navn IF NOT EXISTS FOR (n:Udfald) REQUIRE n.navn IS UNIQUE;
CREATE CONSTRAINT emne_navn IF NOT EXISTS FOR (n:Emne) REQUIRE n.navn IS UNIQUE;
CREATE CONSTRAINT dom_key IF NOT EXISTS FOR (n:Dom) REQUIRE n.key IS UNIQUE;
CREATE CONSTRAINT refafg_key IF NOT EXISTS FOR (n:ReferenceAfgoerelse) REQUIRE n.key IS UNIQUE;
CREATE CONSTRAINT omraade_key IF NOT EXISTS FOR (n:Omraade) REQUIRE n.key IS UNIQUE;

// --- Range-indekser til filtrering ---
CREATE INDEX afg_dato IF NOT EXISTS FOR (n:Afgoerelse) ON (n.dato);
CREATE INDEX afg_aar IF NOT EXISTS FOR (n:Afgoerelse) ON (n.aar);
CREATE INDEX afg_udsteder IF NOT EXISTS FOR (n:Afgoerelse) ON (n.udsteder);
CREATE INDEX afg_jnr IF NOT EXISTS FOR (n:Afgoerelse) ON (n.jnr);
CREATE INDEX dom_sagsnr IF NOT EXISTS FOR (n:Dom) ON (n.sagsnr);
CREATE INDEX omraade_nr IF NOT EXISTS FOR (n:Omraade) ON (n.nr);
CREATE INDEX bestemmelse_retsakt IF NOT EXISTS FOR (n:Bestemmelse) ON (n.retsakt_key);
CREATE INDEX myndighed_type IF NOT EXISTS FOR (n:Myndighed) ON (n.type);

// --- Fuldtekstindeks med dansk analyzer (stemming og stopord) ---
CREATE FULLTEXT INDEX afg_tekst IF NOT EXISTS FOR (n:Afgoerelse) ON EACH [n.titel, n.resume, n.tekst]
OPTIONS {indexConfig: {`fulltext.analyzer`: 'danish'}};
