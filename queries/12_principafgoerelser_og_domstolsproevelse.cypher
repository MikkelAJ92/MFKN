// 12 - Principafgørelser og afgørelser indbragt for domstolene, med hjemmel og emner
MATCH (a:Afgoerelse)
WHERE a.er_principafgoerelse = true OR a.indbragt_for_domstol = true
OPTIONAL MATCH (a)-[:HAR_HJEMMEL]->(b:Bestemmelse)
OPTIONAL MATCH (a)-[:HAR_EMNE]->(e:Emne)
RETURN a.dato AS dato, a.titel AS titel, a.er_principafgoerelse AS princip,
       a.indbragt_for_domstol AS indbragt, collect(DISTINCT b.label) AS hjemmel,
       collect(DISTINCT e.navn) AS emner
ORDER BY a.dato DESC
LIMIT 50;
