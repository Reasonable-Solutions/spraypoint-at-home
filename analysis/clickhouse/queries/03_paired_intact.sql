-- First average repeated measurements WITHIN each graph, then equally weight
-- graphs. All means/ratios below are conditional on successful construction.
WITH per_graph AS (
 SELECT graph_id,p,h,ell,count() AS requested,countIf(spray_status='success') AS supported,
        avgIf(utilization_ratio,spray_status='success') AS graph_utilization_ratio,
        avgIf(hop_ratio,spray_status='success') AS graph_hop_ratio,
        avgIf(toFloat64(utilization_ratio<1-1e-9),spray_status='success') AS better_fraction
 FROM paired WHERE failure_count=0 AND traffic='all-pairs' AND flow_ids=16
 GROUP BY graph_id,p,h,ell
)
SELECT p,h,ell,count() AS graphs,countIf(supported>0) AS graphs_with_measurements,
       round(avg(supported/requested),5) AS mean_graph_support_rate,
       round(avg(graph_utilization_ratio),5) AS mean_graph_utilization_ratio,
       round(avg(graph_hop_ratio),5) AS mean_graph_hop_ratio,
       round(avg(better_fraction),5) AS mean_graph_better_load_fraction
FROM per_graph GROUP BY p,h,ell ORDER BY p,h,ell
