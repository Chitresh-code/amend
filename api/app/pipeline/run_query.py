from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import date

from neo4j import AsyncDriver
from psycopg import AsyncConnection

from app.agents.answer_agent import AnswerEvidence, AnswerOutput
from app.agents.query_agent import ConversationTurnContext, QueryIntent
from app.pipeline.citations import ValidatedCitation, validate_citations
from app.pipeline.evidence import (
    DocumentMetadata,
    Evidence,
    assemble_evidence,
    load_clause_fields,
    load_document_metadata,
    rerank_evidence,
    temporal_validity_component,
)
from app.retrieval.graph_expansion import expand_candidates
from app.retrieval.supersession import resolve_supersession
from app.retrieval.vector_search import search_clauses

# PRD §33: preferred wording when evidence cannot confidently support an
# answer, used verbatim both when retrieval finds nothing and when every
# citation the answer-generation agent proposed failed validation (§32).
INSUFFICIENT_EVIDENCE_MESSAGE = (
    "The available regulatory evidence is insufficient to determine a single "
    "applicable provision confidently."
)

# PRD §20 gives "Top 20-50 clauses" as Stage 1's target range; not exposed as
# a request field (§35's example request has no top_k), so a fixed
# mid-range default is used rather than inventing a caller-facing knob the
# PRD does not specify.
VECTOR_CANDIDATE_TOP_K = 30

# Evidence sent into answer generation, after Stage 5 reranking. Bounds
# prompt size / BYOK token cost; not PRD-specified, a plain engineering
# default like MAX_ATTEMPTS in ARCHITECTURE.md §2.
MAX_ANSWER_EVIDENCE = 15

UnderstandFn = Callable[[str, list[ConversationTurnContext]], Awaitable[QueryIntent]]
GenerateFn = Callable[[str, QueryIntent, list[AnswerEvidence]], Awaitable[AnswerOutput]]


@dataclass
class Confidence:
    overall: float
    citation_coverage: float
    temporal_validity: float


@dataclass
class DocumentSummary:
    document_id: str
    title: str
    regulator: str
    reference_number: str | None


@dataclass
class QueryResult:
    answer: str
    citations: list[ValidatedCitation]
    # PRD §35 lists applicable_documents/regulatory_history in its example
    # response but never defines what populates them (unlike citations, §31,
    # or confidence, §51). Derived mechanically from the validated citations
    # themselves, not a new heuristic: applicable_documents is the distinct
    # set of documents behind an active citation, regulatory_history the
    # distinct set behind a superseded one.
    applicable_documents: list[DocumentSummary]
    regulatory_history: list[DocumentSummary]
    # PRD §27/§28: contradiction detection is deferred (ADR 0005), so this is
    # always empty rather than a fabricated result.
    contradictions: list[object]
    intent: QueryIntent
    confidence: Confidence
    vector_candidate_count: int
    graph_candidate_count: int
    validated_evidence_count: int


def _document_summaries(
    citations: list[ValidatedCitation], *, status: str
) -> list[DocumentSummary]:
    seen: dict[str, DocumentSummary] = {}
    for citation in citations:
        if citation.status != status or citation.document_id in seen:
            continue
        seen[citation.document_id] = DocumentSummary(
            document_id=citation.document_id,
            title=citation.document_title,
            regulator=citation.regulator,
            reference_number=citation.reference_number,
        )
    return list(seen.values())


def _to_answer_evidence(
    item: Evidence, document_metadata: dict[str, DocumentMetadata]
) -> AnswerEvidence:
    document = document_metadata[item.document_id]
    return AnswerEvidence(
        clause_id=item.clause_id,
        clause_number=item.clause_number,
        clause_text=item.text,
        document_id=item.document_id,
        document_title=document.title,
        regulator=document.regulator,
        reference_number=document.reference_number,
        publication_date=document.publication_date,
        status=item.status,
        page_number=item.page_number,
        source_url=document.source_url,
    )


def _empty_evidence_result(intent: QueryIntent, vector_count: int, graph_count: int) -> QueryResult:
    return QueryResult(
        answer=INSUFFICIENT_EVIDENCE_MESSAGE,
        citations=[],
        applicable_documents=[],
        regulatory_history=[],
        contradictions=[],
        intent=intent,
        confidence=Confidence(overall=0.0, citation_coverage=1.0, temporal_validity=0.0),
        vector_candidate_count=vector_count,
        graph_candidate_count=graph_count,
        validated_evidence_count=0,
    )


async def run_query(
    conn: AsyncConnection,
    driver: AsyncDriver,
    *,
    query: str,
    regulator: str | None,
    as_of_date: date | None,
    prior_turns: list[ConversationTurnContext],
    query_vector: list[float],
    embedding_model_id: str,
    understand: UnderstandFn,
    generate: GenerateFn,
) -> QueryResult:
    """PRD §19 (Hybrid Retrieval Pipeline) and §25 (Agent Orchestration),
    single-pass: no targeted-retrieval retry on insufficient evidence and no
    regenerate-on-citation-failure retry (both explicitly deferred to a
    follow-up PR - see the query-pipeline scoping decision). Contradiction
    detection (§27/§28) is not run: see ADR 0005.
    """
    intent = await understand(query, prior_turns)
    effective_regulator = regulator or intent.regulator
    effective_as_of_date = as_of_date or intent.as_of_date

    vector_matches = await search_clauses(
        conn,
        query_vector,
        embedding_model_id,
        top_k=VECTOR_CANDIDATE_TOP_K,
        regulator=effective_regulator,
        as_of_date=effective_as_of_date,
    )

    if not vector_matches:
        return _empty_evidence_result(intent, vector_count=0, graph_count=0)

    expansion = await expand_candidates(driver, vector_matches)
    referenced_clauses = expansion.referenced_clauses

    document_ids = sorted(
        {m.document_id for m in vector_matches} | {r.document_id for r in referenced_clauses}
    )
    clause_ids = sorted(
        {m.clause_id for m in vector_matches} | {r.clause_id for r in referenced_clauses}
    )

    supersession_by_document = await resolve_supersession(driver, document_ids)
    clause_fields = await load_clause_fields(conn, clause_ids)
    document_metadata = await load_document_metadata(conn, document_ids)

    evidence = assemble_evidence(
        vector_matches, referenced_clauses, clause_fields, supersession_by_document
    )
    evidence = rerank_evidence(evidence, intent)[:MAX_ANSWER_EVIDENCE]

    if not evidence:
        return _empty_evidence_result(
            intent, vector_count=len(vector_matches), graph_count=len(referenced_clauses)
        )

    evidence_by_clause_id = {item.clause_id: item for item in evidence}
    answer_evidence = [_to_answer_evidence(item, document_metadata) for item in evidence]

    generated = await generate(query, intent, answer_evidence)

    validation = validate_citations(generated.citations, evidence_by_clause_id, document_metadata)

    answer_text = generated.answer
    if generated.citations and not validation.valid:
        answer_text = INSUFFICIENT_EVIDENCE_MESSAGE

    citation_coverage = (
        len(validation.valid) / len(generated.citations) if generated.citations else 1.0
    )
    cited_evidence = [evidence_by_clause_id[c.clause_id] for c in validation.valid]
    temporal_validity = (
        sum(temporal_validity_component(item) for item in cited_evidence) / len(cited_evidence)
        if cited_evidence
        else 0.0
    )
    overall = (citation_coverage + temporal_validity) / 2

    return QueryResult(
        answer=answer_text,
        citations=validation.valid,
        applicable_documents=_document_summaries(validation.valid, status="active"),
        regulatory_history=_document_summaries(validation.valid, status="superseded"),
        contradictions=[],
        intent=intent,
        confidence=Confidence(
            overall=overall,
            citation_coverage=citation_coverage,
            temporal_validity=temporal_validity,
        ),
        vector_candidate_count=len(vector_matches),
        graph_candidate_count=len(referenced_clauses),
        validated_evidence_count=len(evidence),
    )
