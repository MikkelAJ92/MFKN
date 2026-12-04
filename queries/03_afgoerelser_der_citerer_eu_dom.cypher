// 03 - Afgørelser der citerer en bestemt EU-dom (default: C-461/13, Weser)
// Dom.key har formen "EU:C-461/13", og sagsnr er indekseret.
// @param sagsnr = "C-461/13"
MATCH (a:Afgoerelse)-[c:CITERER_DOM]->(d:Dom {sagsnr: $sagsnr})
RETURN a.dato AS dato, a.jnr AS jnr, a.titel AS titel, d.navn AS dom, c.praemis AS praemisser, a.url AS url
ORDER BY a.dato DESC;
