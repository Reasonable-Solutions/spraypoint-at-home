SELECT 'case_key_duplicates' AS check_name,count()-uniqExact(case_id) AS violations FROM cases
UNION ALL SELECT 'topology_key_duplicates',count()-uniqExact((graph_id,failures_key)) FROM topologies
UNION ALL SELECT 'baseline_key_duplicates',count()-uniqExact((graph_id,seed,traffic,flow_ids,failures_key)) FROM cases WHERE phase='measurement' AND routing='spf_ecmp'
UNION ALL SELECT 'unmatched_spray_cases',(SELECT count() FROM cases WHERE phase='measurement' AND routing='spraypoint')-(SELECT count() FROM paired)
UNION ALL SELECT 'reachable_demand_not_delivered',countIf(abs(reachable_demand-delivered_demand)>1e-10) FROM cases WHERE measured
UNION ALL SELECT 'paired_demand_mismatch',countIf(abs(reachable_demand-spf_reachable_demand)>1e-10) FROM paired WHERE spray_status='success'
UNION ALL SELECT 'sampled_exceeds_permitted',countIf(sampled_paths>permitted_paths AND permitted_complete) FROM pairs
UNION ALL SELECT 'truncated_permitted_pairs',countIf(NOT permitted_complete) FROM pairs
UNION ALL SELECT 'unavailable_disjoint_scores',countIf(shortest_hops IS NOT NULL AND disjoint_status!='exact') FROM pairs
UNION ALL SELECT 'permitted_stretch_below_one',countIf(mean_permitted_stretch<1-1e-10) FROM pairs
