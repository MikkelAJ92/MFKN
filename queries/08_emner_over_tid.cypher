// 08 - Udvikling i antal afgørelser pr. emne over tid
// Én række pr. emne med en tidsserie. Fjern collect for en flad tabel til diagrammer.
MATCH (a:Afgoerelse)-[:HAR_EMNE]->(e:Emne)
WHERE a.aar IS NOT NULL
WITH e.navn AS emne, a.aar AS aar, count(DISTINCT a) AS antal
ORDER BY emne, aar
RETURN emne, sum(antal) AS i_alt, collect({aar: aar, antal: antal}) AS udvikling
ORDER BY i_alt DESC;
