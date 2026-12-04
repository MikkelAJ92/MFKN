// 10 - Hvilke retsakter (love, bekendtgørelser, direktiver) henvises der oftest til pr. lovområde?
// Går via Bestemmelse -[:DEL_AF]-> Retsakt og summerer antal henvisninger i teksten.
MATCH (a:Afgoerelse)-[:I_LOVOMRAADE]->(l:Lovomraade),
      (a)-[h:HENVISER_TIL]->(:Bestemmelse)-[:DEL_AF]->(r:Retsakt)
WITH l.navn AS lovomraade, r.navn AS retsakt, r.type AS type,
     count(DISTINCT a) AS afgoerelser, sum(h.antal) AS henvisninger
RETURN lovomraade, retsakt, type, afgoerelser, henvisninger
ORDER BY lovomraade, henvisninger DESC;
