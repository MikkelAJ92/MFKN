// 01 - Mest anvendte hjemmelsbestemmelser pr. lovområde og år
// Hjemmel = bestemmelserne i indledningen "har truffet afgørelse efter ...".
// Tæller unikke afgørelser (en afgørelse kan have flere lovområder og tælles i hvert).
// @param fra_aar = 2015
// @param top = 5
MATCH (a:Afgoerelse)-[:I_LOVOMRAADE]->(l:Lovomraade),
      (a)-[:HAR_HJEMMEL]->(b:Bestemmelse)
WHERE a.aar >= $fra_aar
WITH l.navn AS lovomraade, a.aar AS aar, b.label AS bestemmelse, count(DISTINCT a) AS antal
ORDER BY lovomraade, aar, antal DESC
WITH lovomraade, aar, collect({bestemmelse: bestemmelse, antal: antal})[0..$top] AS topliste
RETURN lovomraade, aar, topliste
ORDER BY lovomraade, aar;
