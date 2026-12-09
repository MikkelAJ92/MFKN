// Samlet Neo4j 5-skema for hele MFKN-grafen (kernegraf + semantisk lag + praksislag + Meta).
// Alle statements er idempotente (IF NOT EXISTS) og adskilt af semikolon.
// Kommentarer maa ikke indeholde semikolon.
// Vektorindekser (tekstafsnit_embedding, retsspoergsmaal_embedding, praksislinje_embedding)
// oprettes dynamisk med model-dimension af embed.py og praksis/load.py.

// --- Unikke noegler (giver samtidig et indeks pr. label) ---
CREATE CONSTRAINT afg_id IF NOT EXISTS FOR (n:Afgoerelse) REQUIRE n.id IS UNIQUE;
CREATE CONSTRAINT lovomraade_id IF NOT EXISTS FOR (n:Lovomraade) REQUIRE n.id IS UNIQUE;
CREATE CONSTRAINT lovomraade_navn IF NOT EXISTS FOR (n:Lovomraade) REQUIRE n.navn IS UNIQUE;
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
CREATE CONSTRAINT klagertype_navn IF NOT EXISTS FOR (n:KlagerType) REQUIRE n.navn IS UNIQUE;
CREATE CONSTRAINT tekstafsnit_id IF NOT EXISTS FOR (n:Tekstafsnit) REQUIRE n.id IS UNIQUE;
CREATE CONSTRAINT retsspoergsmaal_id IF NOT EXISTS FOR (n:Retsspoergsmaal) REQUIRE n.id IS UNIQUE;
CREATE CONSTRAINT praksislinje_id IF NOT EXISTS FOR (n:Praksislinje) REQUIRE n.id IS UNIQUE;
CREATE CONSTRAINT meta_key IF NOT EXISTS FOR (n:Meta) REQUIRE n.key IS UNIQUE;

// --- Range-indekser til filtrering ---
CREATE INDEX afg_dato IF NOT EXISTS FOR (n:Afgoerelse) ON (n.dato);
CREATE INDEX afg_aar IF NOT EXISTS FOR (n:Afgoerelse) ON (n.aar);
CREATE INDEX afg_udsteder IF NOT EXISTS FOR (n:Afgoerelse) ON (n.udsteder);
CREATE INDEX afg_udsteder_kode IF NOT EXISTS FOR (n:Afgoerelse) ON (n.udsteder_kode);
CREATE INDEX afg_princip IF NOT EXISTS FOR (n:Afgoerelse) ON (n.er_principafgoerelse);
CREATE INDEX afg_domstol IF NOT EXISTS FOR (n:Afgoerelse) ON (n.indbragt_for_domstol);
CREATE INDEX dom_sagsnr IF NOT EXISTS FOR (n:Dom) ON (n.sagsnr);
CREATE INDEX dom_ufr IF NOT EXISTS FOR (n:Dom) ON (n.ufr);
CREATE INDEX omraade_nr IF NOT EXISTS FOR (n:Omraade) ON (n.nr);
CREATE INDEX omraade_type IF NOT EXISTS FOR (n:Omraade) ON (n.type);
CREATE INDEX bestemmelse_retsakt IF NOT EXISTS FOR (n:Bestemmelse) ON (n.retsakt_key);
CREATE INDEX myndighed_type IF NOT EXISTS FOR (n:Myndighed) ON (n.type);
CREATE INDEX udfald_kategori IF NOT EXISTS FOR (n:Udfald) ON (n.kategori);
CREATE INDEX emne_kategori IF NOT EXISTS FOR (n:Emne) ON (n.kategori);
CREATE INDEX tekstafsnit_afg IF NOT EXISTS FOR (n:Tekstafsnit) ON (n.afgoerelse_id);
CREATE INDEX tekstafsnit_sektionstype IF NOT EXISTS FOR (n:Tekstafsnit) ON (n.sektionstype);
CREATE INDEX tekstafsnit_afg_sek IF NOT EXISTS FOR (n:Tekstafsnit) ON (n.afgoerelse_id, n.sektionstype);
CREATE INDEX retsspoergsmaal_dato IF NOT EXISTS FOR (n:Retsspoergsmaal) ON (n.dato);
CREATE INDEX retsspoergsmaal_type IF NOT EXISTS FOR (n:Retsspoergsmaal) ON (n.type);
CREATE INDEX retsspoergsmaal_vaegt IF NOT EXISTS FOR (n:Retsspoergsmaal) ON (n.vaegt);
CREATE INDEX retsspoergsmaal_verif IF NOT EXISTS FOR (n:Retsspoergsmaal) ON (n.citat_verificeret);
CREATE INDEX praksislinje_gruppe IF NOT EXISTS FOR (n:Praksislinje) ON (n.gruppe_id);
CREATE INDEX praksislinje_styrke IF NOT EXISTS FOR (n:Praksislinje) ON (n.styrke);
CREATE INDEX praksislinje_akt IF NOT EXISTS FOR (n:Praksislinje) ON (n.aktualitet);
CREATE INDEX praksislinje_kontrol IF NOT EXISTS FOR (n:Praksislinje) ON (n.kontrol_status);

// --- Fuldtekstindekser med dansk analyzer (stemming og stopord) ---
CREATE FULLTEXT INDEX afg_tekst IF NOT EXISTS FOR (n:Afgoerelse) ON EACH [n.titel, n.resume, n.tekst]
OPTIONS {indexConfig: {`fulltext.analyzer`: 'danish'}};
CREATE FULLTEXT INDEX tekstafsnit_tekst IF NOT EXISTS FOR (n:Tekstafsnit) ON EACH [n.tekst]
OPTIONS {indexConfig: {`fulltext.analyzer`: 'danish'}};
CREATE FULLTEXT INDEX retsspoergsmaal_tekst IF NOT EXISTS FOR (n:Retsspoergsmaal) ON EACH [n.spoergsmaal, n.praksisudsagn]
OPTIONS {indexConfig: {`fulltext.analyzer`: 'danish'}};
CREATE FULLTEXT INDEX praksislinje_tekst IF NOT EXISTS FOR (n:Praksislinje) ON EACH [n.titel, n.gaeldende_praksis]
OPTIONS {indexConfig: {`fulltext.analyzer`: 'danish'}};
