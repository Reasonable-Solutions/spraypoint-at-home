WITH outcomes AS (
 SELECT graph_id,p,h,ell,count() AS requested,countIf(spray_status='success') AS supported,
        avgIf(utilization_ratio,spray_status='success') AS utilization_ratio,
        avgIf(hop_ratio,spray_status='success') AS hop_ratio
 FROM paired WHERE failure_count=0 AND traffic='all-pairs' AND flow_ids=16
 AND (p,h,ell) IN ((1,1,0),(1,1,1),(2,2,1)) GROUP BY graph_id,p,h,ell
)
SELECT arrayFilter(x->x!='geng-connected',families) AS aliases,n,m,p,h,ell,requested,supported,
       round(utilization_ratio,5) AS utilization_ratio,round(hop_ratio,5) AS hop_ratio,graph_id
FROM outcomes INNER JOIN graphs USING(graph_id) WHERE named ORDER BY n,m,graph_id,p,h,ell
