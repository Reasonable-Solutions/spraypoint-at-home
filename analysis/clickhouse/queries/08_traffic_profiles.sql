WITH per_graph AS (
 SELECT graph_id,p,h,ell,traffic,flow_ids,count() AS requested,countIf(spray_status='success') AS supported,
        avgIf(utilization_ratio,spray_status='success') AS graph_util_ratio,
        avgIf(hop_ratio,spray_status='success') AS graph_hop_ratio,
        avgIf(toFloat64(utilization_ratio<1-1e-9),spray_status='success') AS graph_better_fraction
 FROM paired WHERE failure_count=0 AND (p,h,ell) IN ((1,1,0),(2,2,1))
 GROUP BY graph_id,p,h,ell,traffic,flow_ids
)
SELECT p,h,ell,traffic,flow_ids,count() AS graphs,countIf(supported>0) AS measured_graphs,
       round(avg(supported/requested),5) AS graph_support_rate,
       round(avg(graph_util_ratio),5) AS mean_graph_util_ratio,
       round(avg(graph_hop_ratio),5) AS mean_graph_hop_ratio,
       round(avg(graph_better_fraction),5) AS mean_graph_better_fraction
FROM per_graph GROUP BY p,h,ell,traffic,flow_ids ORDER BY p,h,ell,traffic,flow_ids
