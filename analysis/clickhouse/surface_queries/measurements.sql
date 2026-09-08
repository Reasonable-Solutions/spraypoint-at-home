SELECT c.graph_id,c.routing,c.seed,c.p,c.h,c.ell,c.traffic,c.flow_ids,c.status,
       c.max_utilization,c.mean_delivered_hops,c.reachable_demand,c.delivered_demand,
       c.achieved_levels,c.shortened_fanouts,c.exhausted_frontiers,
       ps.reachable_pairs,ps.truncated_pairs,ps.disjoint_unavailable_pairs,
       ps.mean_sampled_paths,ps.mean_permitted_paths,ps.mean_permitted_edge_disjoint,
       ps.mean_permitted_stretch
FROM cases c LEFT JOIN pair_summary ps USING(case_id)
WHERE c.phase='measurement' AND c.failure_count=0
ORDER BY c.graph_id,c.routing,c.seed,c.p,c.h,c.ell,c.traffic,c.flow_ids
SETTINGS join_use_nulls=1,output_format_json_quote_64bit_integers=0
