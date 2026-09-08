WITH matched AS (
 SELECT s.graph_id AS graph_id,s.seed AS seed,s.p AS p,s.h AS h,s.ell AS ell,
        ps.mean_sampled_paths AS spray_sampled,pb.mean_sampled_paths AS spf_sampled,
        ps.mean_permitted_paths AS spray_permitted,pb.mean_permitted_paths AS spf_permitted,
        ps.mean_permitted_edge_disjoint AS spray_disjoint,pb.mean_permitted_edge_disjoint AS spf_disjoint,
        ps.mean_edge_jaccard AS spray_jaccard,pb.mean_edge_jaccard AS spf_jaccard
 FROM cases s INNER JOIN cases b ON s.graph_id=b.graph_id AND s.seed=b.seed AND s.traffic=b.traffic
 AND s.flow_ids=b.flow_ids AND s.failures_key=b.failures_key
 INNER JOIN pair_summary ps ON s.case_id=ps.case_id INNER JOIN pair_summary pb ON b.case_id=pb.case_id
 WHERE s.routing='spraypoint' AND b.routing='spf_ecmp' AND s.status='success'
 AND s.failure_count=0 AND s.traffic='all-pairs' AND s.flow_ids=16
 AND (s.p,s.h,s.ell) IN ((1,1,0),(2,2,1))
), per_graph AS (
 SELECT graph_id,p,h,ell,avg(spray_sampled) AS a,avg(spf_sampled) AS b,
        avg(spray_permitted) AS c,avg(spf_permitted) AS d,
        avg(spray_disjoint) AS e,avg(spf_disjoint) AS f
 FROM matched GROUP BY graph_id,p,h,ell
)
SELECT p,h,ell,count() AS supported_graphs,
       round(avg(a),5) AS spray_sampled_paths,round(avg(b),5) AS spf_sampled_paths,
       round(avg(c),5) AS spray_permitted_paths,round(avg(d),5) AS spf_permitted_paths,
       round(avg(e),5) AS spray_edge_disjoint,round(avg(f),5) AS spf_edge_disjoint
FROM per_graph GROUP BY p,h,ell ORDER BY p,h,ell
