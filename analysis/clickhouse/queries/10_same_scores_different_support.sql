WITH rates AS (
 SELECT graph_id,avg(status='success') AS support_rate
 FROM cases WHERE phase='construction' AND p=1 AND ell=1 GROUP BY graph_id
)
SELECT n,m,min_degree,max_degree,diameter,edge_connectivity,vertex_connectivity,expansion,conductance,
       count() AS graphs,min(support_rate) AS min_support,max(support_rate) AS max_support,
       argMin(graph_id,(support_rate,graph_id)) AS low_graph,
       argMin(graph_id,(-support_rate,graph_id)) AS high_graph
FROM rates INNER JOIN graphs USING(graph_id)
WHERE n=8
GROUP BY n,m,min_degree,max_degree,diameter,edge_connectivity,vertex_connectivity,expansion,conductance
HAVING graphs>=5 AND max_support-min_support>=0.75
ORDER BY m,graphs DESC LIMIT 10
