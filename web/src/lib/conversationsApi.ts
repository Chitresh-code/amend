import { apiRequest } from './api';

export interface Conversation {
  conversation_id: string;
  title: string | null;
  pinned: boolean;
  last_active_at: string;
}

export interface ConversationTurn {
  turn_index: number;
  question: string;
  answer: string;
  created_at: string;
}

export interface ConversationDetail extends Conversation {
  turns: ConversationTurn[];
}

export function listConversations(): Promise<Conversation[]> {
  return apiRequest<Conversation[]>('/v1/conversations');
}

export function getConversation(conversationId: string): Promise<ConversationDetail> {
  return apiRequest<ConversationDetail>(`/v1/conversations/${conversationId}`);
}

export function setConversationPinned(
  conversationId: string,
  pinned: boolean,
): Promise<Conversation> {
  return apiRequest<Conversation>(`/v1/conversations/${conversationId}`, {
    method: 'PATCH',
    body: { pinned },
  });
}

export function deleteConversation(conversationId: string): Promise<void> {
  return apiRequest<void>(`/v1/conversations/${conversationId}`, { method: 'DELETE' });
}
