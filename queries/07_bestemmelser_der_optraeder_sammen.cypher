// 07 - Co-citation: bestemmelser der ofte henvises til i samme afgørelse
// a.id < b.id undgår dubletter (par tælles én gang). Hæv grænsen for at fjerne støj i stort korpus.
// @param min_faelles = 1
MATCH (a:Bestemmelse)<-[:HENVISER_TIL]-(afg:Afgoerelse)-[:HENVISER_TIL]->(b:Bestemmelse)
WHERE a.key < b.key
WITH a, b, count(DISTINCT afg) AS faelles_afgoerelser
WHERE faelles_afgoerelser >= $min_faelles
RETURN a.label AS bestemmelse_a, b.label AS bestemmelse_b, faelles_afgoerelser
ORDER BY faelles_afgoerelser DESC, bestemmelse_a, bestemmelse_b
LIMIT 50;
