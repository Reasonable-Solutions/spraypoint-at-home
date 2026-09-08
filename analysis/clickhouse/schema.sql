-- Applied only inside the loader's newly created database.
CREATE TABLE raw_catalog (raw String CODEC(ZSTD(3))) ENGINE=MergeTree ORDER BY tuple();
CREATE TABLE raw_observations (raw String CODEC(ZSTD(3))) ENGINE=MergeTree ORDER BY tuple();
CREATE TABLE raw_failures (raw String CODEC(ZSTD(3))) ENGINE=MergeTree ORDER BY tuple();
CREATE TABLE provenance (raw String CODEC(ZSTD(3))) ENGINE=MergeTree ORDER BY tuple();

