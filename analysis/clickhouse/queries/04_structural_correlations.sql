-- Exploratory within-(n,m) correlations, not causal effects or independent
-- seed samples. Parameters fixed; graph success is the average over four seeds.
WITH rates AS (
 SELECT graph_id,avg(status='success') AS support_rate
 FROM cases WHERE phase='construction' AND p=1 AND ell=1 GROUP BY graph_id
)
SELECT n,m,count() AS graphs,round(avg(support_rate),5) AS mean_support_rate,
       round(corr(expansion,support_rate),5) AS corr_expansion,
       round(corr(toFloat64(edge_connectivity),support_rate),5) AS corr_edge_connectivity,
       round(corr(toFloat64(diameter),support_rate),5) AS corr_diameter,
       round(corr(toFloat64(max_degree),support_rate),5) AS corr_max_degree
FROM rates INNER JOIN graphs USING(graph_id)
GROUP BY n,m HAVING graphs>=50 ORDER BY n,m
