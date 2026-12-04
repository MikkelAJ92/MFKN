// 02 - Udfaldsfordeling pr. type af påklaget myndighed, inkl. andel medhold til klager
// medhold_for_klager er true for ophævelse/hjemvisning/ændring/medhold, false for stadfæstelse,
// og null for afvisning m.fl. (indgår ikke i andelen).
MATCH (a:Afgoerelse)-[:PAAKLAGET_AFGOERELSE_FRA]->(m:Myndighed),
      (a)-[:HAR_UDFALD]->(u:Udfald)
WITH m.type AS myndighedstype, u,
     count(DISTINCT a) AS antal
WITH myndighedstype,
     sum(antal) AS udfald_i_alt,
     sum(CASE WHEN u.medhold_for_klager = true THEN antal ELSE 0 END) AS medhold,
     sum(CASE WHEN u.medhold_for_klager = false THEN antal ELSE 0 END) AS ikke_medhold,
     collect({udfald: u.navn, antal: antal}) AS fordeling
RETURN myndighedstype, udfald_i_alt, medhold, ikke_medhold,
       CASE WHEN medhold + ikke_medhold = 0 THEN null
            ELSE round(100.0 * medhold / (medhold + ikke_medhold), 1) END AS andel_medhold_for_klager_pct,
       fordeling
ORDER BY udfald_i_alt DESC;
