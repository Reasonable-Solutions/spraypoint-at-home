SELECT graph_id,n,m,min_degree,max_degree,regular,deep,families
FROM graphs ORDER BY graph_id
SETTINGS output_format_json_quote_64bit_integers=0
