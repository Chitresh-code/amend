-- DATA_MODEL.md §1.7

CREATE TABLE query_telemetry (
    query_id            UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id               UUID NOT NULL REFERENCES users(id),
    api_key_id            UUID REFERENCES api_keys(id),
    intent                TEXT,
    extracted_entities    JSONB,
    extracted_concepts    JSONB,
    requested_date        DATE,
    model_provider        TEXT,
    model_id              TEXT,
    embedding_model_id    TEXT REFERENCES embedding_models(embedding_model_id),
    vector_candidates     INT,
    graph_candidates      INT,
    validated_evidence    INT,
    final_citations       JSONB,
    latency_ms            INT,
    token_usage           JSONB,
    created_at            TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX idx_query_telemetry_created_at ON query_telemetry (created_at);
