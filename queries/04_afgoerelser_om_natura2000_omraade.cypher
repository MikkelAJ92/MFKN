// 04 - Afgørelser der vedrører et bestemt Natura 2000-område (inkl. tilknyttede H/F/Ramsar-delområder)
// Omraade.key har formen "natura2000:162". Rettes til andre typer: "habitatomraade:H143" osv.
// @param nr = "162"
MATCH (n2k:Omraade {type: 'natura2000', nr: $nr})
MATCH (a:Afgoerelse)-[v:VEDROERER_OMRAADE]->(o:Omraade)
WHERE o = n2k OR (o)-[:DEL_AF_OMRAADE]->(n2k)
OPTIONAL MATCH (a)-[:HAR_UDFALD]->(u:Udfald)
RETURN coalesce(n2k.navn, o.navn) AS omraade, a.dato AS dato, a.titel AS titel,
       collect(DISTINCT u.navn) AS udfald, head(collect(v.uddrag)) AS uddrag, a.url AS url
ORDER BY a.dato DESC;
