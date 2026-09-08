SELECT phase,routing,status,count() AS cases,uniqExact(graph_id) AS graphs,
       sum(delivered_flows) AS delivered_flows,sum(unreachable_flows) AS physically_unreachable_flows
FROM cases GROUP BY phase,routing,status ORDER BY phase,routing,status
