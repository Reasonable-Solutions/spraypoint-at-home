CREATE TABLE graphs ENGINE=MergeTree ORDER BY graph_id AS
SELECT JSONExtractString(raw,'id') AS graph_id,
       JSONExtractString(raw,'shape') AS shape,
       arrayDistinct(arrayMap(x->JSONExtractString(x,'generator'), JSONExtractArrayRaw(raw,'origins'))) AS families,
       arrayExists(x->x!='geng-connected',families) AS named,
       JSONExtractBool(raw,'deep') AS deep,
       toUInt16(JSONExtractUInt(raw,'scores','n')) AS n,
       toUInt16(JSONExtractUInt(raw,'scores','m')) AS m,
       arrayMin(arrayMap(x->toUInt16(x),JSONExtractKeys(raw,'scores','degrees'))) AS min_degree,
       arrayMax(arrayMap(x->toUInt16(x),JSONExtractKeys(raw,'scores','degrees'))) AS max_degree,
       2.0*m/n AS mean_degree,
       min_degree=max_degree AS regular,
       JSONExtract(raw,'scores','diameter','value','Nullable(UInt16)') AS diameter,
       JSONExtract(raw,'scores','edge_connectivity','value','Nullable(UInt16)') AS edge_connectivity,
       JSONExtract(raw,'scores','vertex_connectivity','value','Nullable(UInt16)') AS vertex_connectivity,
       JSONExtractFloat(raw,'scores','density','value','numerator')/nullIf(JSONExtractFloat(raw,'scores','density','value','denominator'),0) AS density,
       JSONExtractFloat(raw,'scores','edge_expansion','value','numerator')/nullIf(JSONExtractFloat(raw,'scores','edge_expansion','value','denominator'),0) AS expansion,
       JSONExtractFloat(raw,'scores','conductance','value','numerator')/nullIf(JSONExtractFloat(raw,'scores','conductance','value','denominator'),0) AS conductance,
       JSONExtractFloat(raw,'scores','mean_finite_distance','value','numerator')/nullIf(JSONExtractFloat(raw,'scores','mean_finite_distance','value','denominator'),0) AS mean_distance,
       JSONExtract(raw,'scores','spectrum','Ok','normalized_laplacian_lambda2','Nullable(Float64)') AS spectral_gap
FROM raw_catalog;

CREATE TABLE topologies ENGINE=MergeTree ORDER BY (graph_id,failures_key) AS
SELECT graph_id,failures_key,
       toUInt16(JSONExtractUInt(scores,'n')) AS n,
       toUInt16(JSONExtractUInt(scores,'m')) AS m,
       JSONExtractBool(scores,'connected') AS connected,
       JSONExtract(scores,'diameter','value','Nullable(UInt16)') AS diameter,
       JSONExtract(scores,'edge_connectivity','value','Nullable(UInt16)') AS edge_connectivity,
       JSONExtract(scores,'vertex_connectivity','value','Nullable(UInt16)') AS vertex_connectivity,
       JSONExtractFloat(scores,'edge_expansion','value','numerator')/nullIf(JSONExtractFloat(scores,'edge_expansion','value','denominator'),0) AS expansion,
       JSONExtractFloat(scores,'conductance','value','numerator')/nullIf(JSONExtractFloat(scores,'conductance','value','denominator'),0) AS conductance
FROM (
 SELECT JSONExtractString(raw,'id') AS graph_id,'[]' AS failures_key,JSONExtractRaw(raw,'scores') AS scores FROM raw_catalog
 UNION ALL
 SELECT JSONExtractString(raw,'graph_id'),JSONExtractRaw(raw,'failure','failures'),JSONExtractRaw(raw,'failure','scores') FROM raw_failures
);

CREATE TABLE cases ENGINE=MergeTree ORDER BY (graph_id,traffic,routing,p,h,ell,seed,flow_ids,failures_key) AS
SELECT JSONExtractString(raw,'case_id') AS case_id,
       JSONExtractString(raw,'graph_id') AS graph_id,
       JSONExtractString(raw,'scheduled','routing') AS routing,
       JSONExtractUInt(raw,'scheduled','seed') AS seed,
       toUInt16(JSONExtractUInt(raw,'scheduled','params','p')) AS p,
       toUInt16(JSONExtractUInt(raw,'scheduled','params','h')) AS h,
       toUInt16(JSONExtractUInt(raw,'scheduled','params','levels')) AS ell,
       JSONExtractString(raw,'scheduled','traffic') AS traffic,
       if(traffic='','construction','measurement') AS phase,
       toUInt16(JSONExtractUInt(raw,'scheduled','flow_ids')) AS flow_ids,
       JSONExtractRaw(raw,'scheduled','failures') AS failures_key,
       length(JSONExtractArrayRaw(raw,'scheduled','failures')) AS failure_count,
       arrayStringConcat(arrayMap(x->JSONExtractString(x,'kind'),JSONExtractArrayRaw(raw,'scheduled','failures')),'+') AS failure_kind,
       JSONExtractString(raw,'status') AS status,
       JSONExtractString(raw,'error','reason') AS unsupported_reason,
       JSONExtractString(raw,'forwarding_digest') AS forwarding_digest,
       JSONExtract(raw,'achieved_levels','Array(UInt16)') AS achieved_levels,
       JSONExtractUInt(raw,'shortened_fanouts') AS shortened_fanouts,
       JSONExtractUInt(raw,'exhausted_frontiers') AS exhausted_frontiers,
       JSONExtract(raw,'restoration_matches','Nullable(Bool)') AS restoration_matches,
       JSONExtractRaw(raw,'measurement')!='null' AS measured,
       JSONExtractUInt(raw,'measurement','delivered_flows') AS delivered_flows,
       JSONExtractUInt(raw,'measurement','physically_unreachable_flows') AS unreachable_flows,
       JSONExtractFloat(raw,'measurement','offered_demand','numerator')/nullIf(JSONExtractFloat(raw,'measurement','offered_demand','denominator'),0) AS offered_demand,
       JSONExtractFloat(raw,'measurement','reachable_demand','numerator')/nullIf(JSONExtractFloat(raw,'measurement','reachable_demand','denominator'),0) AS reachable_demand,
       JSONExtractFloat(raw,'measurement','delivered_demand','numerator')/nullIf(JSONExtractFloat(raw,'measurement','delivered_demand','denominator'),0) AS delivered_demand,
       JSONExtractFloat(raw,'measurement','max_utilization','numerator')/nullIf(JSONExtractFloat(raw,'measurement','max_utilization','denominator'),0) AS max_utilization,
       arraySum(arrayMap(x->toFloat64(x.1)*toFloat64(x.2),JSONExtractKeysAndValuesRaw(raw,'measurement','hop_histogram')))/nullIf(toFloat64(delivered_flows),0) AS mean_delivered_hops
FROM raw_observations;

CREATE TABLE pairs ENGINE=MergeTree ORDER BY (case_id,src,dst) AS
SELECT JSONExtractString(raw,'case_id') AS case_id,
       toUInt32(JSONExtractUInt(pair,'src')) AS src,
       toUInt32(JSONExtractUInt(pair,'dst')) AS dst,
       JSONExtract(pair,'shortest_hops','Nullable(UInt16)') AS shortest_hops,
       JSONExtractUInt(pair,'sampled_paths') AS sampled_paths,
       JSONExtractUInt(pair,'sampled_first_hops') AS sampled_first_hops,
       JSONExtractBool(pair,'permitted','complete') AS permitted_complete,
       JSONExtractUInt(pair,'permitted','path_count') AS permitted_paths,
       JSONExtractUInt(pair,'permitted','first_hops') AS permitted_first_hops,
       JSONExtractFloat(pair,'permitted','mean_stretch','value','numerator')/nullIf(JSONExtractFloat(pair,'permitted','mean_stretch','value','denominator'),0) AS mean_permitted_stretch,
       JSONExtractString(pair,'permitted','max_edge_disjoint','status') AS disjoint_status,
       JSONExtract(pair,'permitted','max_edge_disjoint','value','Nullable(UInt16)') AS permitted_edge_disjoint,
       JSONExtractUInt(pair,'permitted','disjoint_lower_bound') AS disjoint_lower_bound,
       JSONExtractFloat(pair,'permitted','mean_edge_jaccard','value','numerator')/nullIf(JSONExtractFloat(pair,'permitted','mean_edge_jaccard','value','denominator'),0) AS mean_edge_jaccard
FROM raw_observations ARRAY JOIN JSONExtractArrayRaw(raw,'measurement','pairs') AS pair;

CREATE TABLE link_loads ENGINE=MergeTree ORDER BY (case_id,link,src,dst) AS
SELECT JSONExtractString(raw,'case_id') AS case_id,
       toUInt32(JSONExtractUInt(load,'link')) AS link,
       toUInt32(JSONExtractUInt(load,'from')) AS src,
       toUInt32(JSONExtractUInt(load,'to')) AS dst,
       JSONExtractUInt(load,'capacity') AS capacity,
       JSONExtractFloat(load,'demand','numerator')/nullIf(JSONExtractFloat(load,'demand','denominator'),0) AS demand,
       JSONExtractFloat(load,'utilization','numerator')/nullIf(JSONExtractFloat(load,'utilization','denominator'),0) AS utilization
FROM raw_observations ARRAY JOIN JSONExtractArrayRaw(raw,'measurement','directional_load') AS load;

CREATE TABLE pair_summary ENGINE=MergeTree ORDER BY case_id AS
SELECT case_id,count() AS endpoint_pairs,countIf(shortest_hops IS NOT NULL) AS reachable_pairs,
       countIf(NOT permitted_complete) AS truncated_pairs,
       countIf(shortest_hops IS NOT NULL AND disjoint_status!='exact') AS disjoint_unavailable_pairs,
       avgIf(toFloat64(sampled_paths),shortest_hops IS NOT NULL) AS mean_sampled_paths,
       avgIf(toFloat64(sampled_first_hops),shortest_hops IS NOT NULL) AS mean_sampled_first_hops,
       avgIf(toFloat64(permitted_paths),shortest_hops IS NOT NULL AND permitted_complete) AS mean_permitted_paths,
       avg(mean_permitted_stretch) AS mean_permitted_stretch,
       avgIf(toFloat64(permitted_edge_disjoint),shortest_hops IS NOT NULL) AS mean_permitted_edge_disjoint,
       avg(mean_edge_jaccard) AS mean_edge_jaccard
FROM pairs GROUP BY case_id;

-- Exact matched comparisons: do NOT join baselines on p/h/ell (baseline uses
-- dummy params). Every other treatment/input key must match, including failure.
CREATE VIEW paired AS
SELECT s.case_id,s.graph_id,s.seed,s.p,s.h,s.ell,s.traffic,s.flow_ids,s.failures_key,s.failure_count,s.failure_kind,
       s.status AS spray_status,b.status AS spf_status,
       s.max_utilization AS spray_utilization,b.max_utilization AS spf_utilization,
       s.max_utilization/nullIf(b.max_utilization,0) AS utilization_ratio,
       s.mean_delivered_hops AS spray_hops,b.mean_delivered_hops AS spf_hops,
       s.mean_delivered_hops/nullIf(b.mean_delivered_hops,0) AS hop_ratio,
       s.reachable_demand,b.reachable_demand AS spf_reachable_demand,
       s.offered_demand,s.delivered_demand,
       s.forwarding_digest AS spray_fib,b.forwarding_digest AS spf_fib
FROM cases AS s INNER JOIN cases AS b
ON s.graph_id=b.graph_id AND s.seed=b.seed AND s.traffic=b.traffic
AND s.flow_ids=b.flow_ids AND s.failures_key=b.failures_key
WHERE s.phase='measurement' AND s.routing='spraypoint'
AND b.phase='measurement' AND b.routing='spf_ecmp';
