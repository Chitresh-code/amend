-- DATA_MODEL.md §1.8

CREATE TABLE conversation_turns (
    turn_id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    conversation_id  UUID NOT NULL REFERENCES conversations(conversation_id),
    turn_index        INT NOT NULL,
    query_id          UUID NOT NULL REFERENCES query_telemetry(query_id),
    question          TEXT NOT NULL,
    answer            TEXT NOT NULL,
    created_at        TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (conversation_id, turn_index)
);

CREATE INDEX idx_conversation_turns_conversation ON conversation_turns (conversation_id, turn_index);
