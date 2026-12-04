// 06 - Fuldtekstsøgning (dansk analyzer) kombineret med grafnavigation og filtrering
// Lucene-syntaks understøttes, fx "klapning AND tilladelse" eller "\"opsættende virkning\"".
// Her: afgørelser om søgeordet, fra og med et år, hvor udfaldet er medhold til klager.
// @param soeg = "klapning"
// @param fra_aar = 2010
CALL db.index.fulltext.queryNodes('afg_tekst', $soeg) YIELD node AS a, score
WHERE a.aar >= $fra_aar
MATCH (a)-[:HAR_UDFALD]->(u:Udfald {medhold_for_klager: true})
OPTIONAL MATCH (a)-[:HAR_HJEMMEL]->(b:Bestemmelse)
RETURN a.dato AS dato, a.titel AS titel, u.navn AS udfald, collect(DISTINCT b.label) AS hjemmel,
       round(score, 2) AS score, a.url AS url
ORDER BY score DESC
LIMIT 25;
