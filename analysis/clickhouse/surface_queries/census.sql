SELECT g.n,g.max_degree,
       multiIf(g.m=g.n-1,'tree',g.m=g.n,'unicyclic','multicyclic') AS graph_class,
       g.regular,c.p,c.ell,uniqExact(c.graph_id) AS graphs,count() AS requested,
       countIf(c.status='success') AS supported,
       countIf(c.status='success' AND c.exhausted_frontiers>0) AS early_stop,
       countIf(c.status='success' AND c.shortened_fanouts>0) AS shortened
FROM cases c INNER JOIN graphs g USING(graph_id)
WHERE c.phase='construction' AND c.routing='spraypoint' AND c.h=1
GROUP BY g.n,g.max_degree,graph_class,g.regular,c.p,c.ell
ORDER BY g.n,g.max_degree,graph_class,g.regular,c.p,c.ell
SETTINGS output_format_json_quote_64bit_integers=0
