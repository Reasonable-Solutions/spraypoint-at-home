-- Fixed p/h/ell and four routing seeds per graph: no degree-weighted pooling.
SELECT g.n,c.p,c.ell,count() AS graph_seed_cases,uniqExact(c.graph_id) AS graphs,
       round(avg(c.status='success'),6) AS support_rate
FROM cases c INNER JOIN graphs g USING(graph_id)
WHERE c.phase='construction' AND c.p IN (1,2) AND c.ell IN (0,1,2)
GROUP BY g.n,c.p,c.ell ORDER BY c.p,c.ell,g.n
