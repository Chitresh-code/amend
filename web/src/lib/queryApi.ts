import { apiRequest } from './api';

export interface ModelSelection {
  provider: string;
  model_id: string;
}

export interface Citation {
  document_id: string;
  document_title: string;
  regulator: string;
  reference_number: string | null;
  publication_date: string | null;
  clause_id: string;
  clause_number: string;
  clause_text: string;
  status: 'active' | 'superseded';
  page: number | null;
  source_url: string;
}

export interface DocumentSummary {
  document_id: string;
  title: string;
  regulator: string;
  reference_number: string | null;
}

export interface Confidence {
  overall: number;
  citation_coverage: number;
  temporal_validity: number;
}

export interface QueryResponse {
  answer: string;
  citations: Citation[];
  applicable_documents: DocumentSummary[];
  regulatory_history: DocumentSummary[];
  confidence: Confidence;
  conversation_id: string;
}

export function submitQuery(params: {
  query: string;
  model: ModelSelection;
  conversationId?: string | null;
}): Promise<QueryResponse> {
  return apiRequest<QueryResponse>('/v1/query', {
    method: 'POST',
    body: {
      query: params.query,
      model: params.model,
      conversation_id: params.conversationId ?? null,
    },
  });
}
