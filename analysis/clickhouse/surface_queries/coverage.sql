SELECT phase,failure_count>0 AS failed,routing,count() AS cases,
       uniqExact(graph_id) AS graphs,arraySort(groupUniqArray(tuple(p,h,ell))) AS configurations
FROM cases GROUP BY phase,failed,routing ORDER BY phase,failed,routing
SETTINGS output_format_json_quote_64bit_integers=0
