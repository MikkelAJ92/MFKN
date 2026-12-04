// 05 - Citationsnetværk: de mest citerede nævnsafgørelser
// Citater til afgørelser i korpus (Afgoerelse) og til uløste henvisninger (ReferenceAfgoerelse)
// vises hver for sig (top 20 af hver).
CALL {
  MATCH (citeret:Afgoerelse)<-[:CITERER_AFGOERELSE]-(citerende:Afgoerelse)
  WITH citeret, count(DISTINCT citerende) AS antal_citerende
  ORDER BY antal_citerende DESC
  LIMIT 20
  RETURN 'i korpus' AS type, citeret.jnr AS jnr, citeret.titel AS titel, citeret.dato AS dato, antal_citerende
  UNION
  MATCH (ref:ReferenceAfgoerelse)<-[:CITERER_AFGOERELSE]-(citerende:Afgoerelse)
  WITH ref, count(DISTINCT citerende) AS antal_citerende
  ORDER BY antal_citerende DESC
  LIMIT 20
  RETURN 'uløst reference' AS type, [ref.jnr] AS jnr, ref.raw AS titel, ref.dato AS dato, antal_citerende
}
RETURN type, jnr, titel, dato, antal_citerende
ORDER BY type, antal_citerende DESC;
