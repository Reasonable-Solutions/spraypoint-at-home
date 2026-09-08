WITH per_graph AS (
 SELECT graph_id,p,h,ell,failure_kind,count() AS requested,countIf(spray_status='success') AS supported,
        avgIf(utilization_ratio,spray_status='success' AND reachable_demand>0) AS utilization_ratio,
        avgIf(hop_ratio,spray_status='success' AND reachable_demand>0) AS hop_ratio
 FROM paired WHERE failure_count>0 AND traffic='all-pairs' AND flow_ids=16
 GROUP BY graph_id,p,h,ell,failure_kind
)
SELECT p,h,ell,failure_kind,count() AS graphs,round(avg(supported/requested),5) AS mean_graph_support_rate,
       round(avg(utilization_ratio),5) AS mean_graph_utilization_ratio,
       round(avg(hop_ratio),5) AS mean_graph_hop_ratio
FROM per_graph GROUP BY p,h,ell,failure_kind ORDER BY p,h,ell,failure_kind
