// 11 - Citationskæder: afgørelser der (indirekte) bygger på en given afgørelse (op til 3 led)
// Find alle afgørelser der citerer afgørelsen med det angivne jnr direkte eller via andre afgørelser.
// @param jnr = "18/05061"
MATCH (rod:Afgoerelse) WHERE $jnr IN rod.jnr
MATCH p = (a:Afgoerelse)-[:CITERER_AFGOERELSE*1..3]->(rod)
RETURN a.dato AS dato, a.jnr AS jnr, a.titel AS titel, length(p) AS led
ORDER BY led, dato DESC;
