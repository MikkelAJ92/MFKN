// 09 - Kommuner hvis afgørelser oftest ophæves (evt. med hjemvisning)
// Kommunen findes via Myndighed -[:ER_KOMMUNE]-> Kommune. Andelen beregnes ud af afgørelser
// med entydigt udfald (stadfæstelse/ophævelse osv.).
MATCH (a:Afgoerelse)-[:PAAKLAGET_AFGOERELSE_FRA]->(m:Myndighed)-[:ER_KOMMUNE]->(k:Kommune),
      (a)-[:HAR_UDFALD]->(u:Udfald)
WITH k.navn AS kommune,
     count(DISTINCT CASE WHEN u.navn IN ['Ophævelse', 'Ophævelse og hjemvisning'] THEN a END) AS ophaevelser,
     count(DISTINCT CASE WHEN u.medhold_for_klager IS NOT NULL THEN a END) AS afgjorte
RETURN kommune, ophaevelser, afgjorte,
       CASE WHEN afgjorte = 0 THEN null ELSE round(100.0 * ophaevelser / afgjorte, 1) END AS andel_pct
ORDER BY ophaevelser DESC, afgjorte DESC
LIMIT 20;
