-- DATA_MODEL.md §1.9
CREATE TABLE unresolved_references (
    source_document_id  TEXT NOT NULL REFERENCES documents(document_id) ON DELETE CASCADE,
    reference_number    TEXT NOT NULL,
    relationship_type   TEXT NOT NULL
        CHECK (relationship_type IN ('AMENDS', 'SUPERSEDES', 'CLARIFIES', 'CONSOLIDATES', 'WITHDRAWS')),
    confidence           DOUBLE PRECISION NOT NULL,
    created_at            TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (source_document_id, reference_number, relationship_type)
);

CREATE INDEX idx_unresolved_references_reference_number ON unresolved_references (reference_number);
