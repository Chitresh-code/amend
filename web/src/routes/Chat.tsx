import { useEffect, useState, type KeyboardEvent, type ReactNode } from 'react';
import { Link } from 'react-router-dom';
import { ApiError } from '../lib/api';
import { useAuth } from '../lib/auth';
import {
  deleteConversation,
  getConversation,
  listConversations,
  setConversationPinned,
  type Conversation,
} from '../lib/conversationsApi';
import { listCredentials, type Credential } from '../lib/credentialsApi';
import { submitQuery, type Citation, type Confidence, type DocumentSummary } from '../lib/queryApi';
import './Chat.css';

const SUGGESTIONS = [
  'What are the current KYC requirements for onboarding a corporate customer?',
  'Has the outsourcing framework for NBFCs changed in the last year?',
  'What disclosures does SEBI require for related-party transactions?',
];

interface DisplayTurn {
  question: string;
  answer: string;
  citations?: Citation[];
  applicableDocuments?: DocumentSummary[];
  regulatoryHistory?: DocumentSummary[];
  confidence?: Confidence;
}

function errorMessage(err: unknown): string {
  return err instanceof ApiError ? err.message : 'Network error.';
}

// answer_agent.py's system prompt contracts `answer` to markdown built from
// exactly `## Heading` lines, plain paragraphs, and `- ` bullets (no inline
// emphasis/links) - this renders that specific contract as React elements
// rather than pulling in a general-purpose markdown parser.
function renderAnswerBody(text: string) {
  const blocks: ReactNode[] = [];
  let paragraph: string[] = [];
  let bullets: string[] = [];

  const flushParagraph = () => {
    if (paragraph.length > 0) {
      blocks.push(<p key={blocks.length}>{paragraph.join(' ')}</p>);
      paragraph = [];
    }
  };
  const flushBullets = () => {
    if (bullets.length > 0) {
      blocks.push(
        <ul key={blocks.length}>
          {bullets.map((item, i) => (
            <li key={i}>{item}</li>
          ))}
        </ul>,
      );
      bullets = [];
    }
  };

  for (const rawLine of text.split('\n')) {
    const line = rawLine.trim();
    if (line.startsWith('## ')) {
      flushParagraph();
      flushBullets();
      blocks.push(<h3 key={blocks.length}>{line.slice(3)}</h3>);
    } else if (line.startsWith('- ')) {
      flushParagraph();
      bullets.push(line.slice(2));
    } else if (line === '') {
      flushParagraph();
      flushBullets();
    } else {
      flushBullets();
      paragraph.push(line);
    }
  }
  flushParagraph();
  flushBullets();

  return blocks;
}

function DocumentList({ title, documents }: { title: string; documents: DocumentSummary[] }) {
  if (documents.length === 0) return null;
  return (
    <div className="chat-answer-section">
      <h3>{title}</h3>
      <ul className="chat-document-list">
        {documents.map((d) => (
          <li key={d.document_id}>
            {d.title} <span className="chat-muted">&middot; {d.regulator}</span>
          </li>
        ))}
      </ul>
    </div>
  );
}

function AnswerTurn({ turn }: { turn: DisplayTurn }) {
  return (
    <div className="chat-turn">
      <div className="chat-question">{turn.question}</div>
      <div className="chat-answer">
        {renderAnswerBody(turn.answer)}

        {turn.citations && turn.citations.length > 0 && (
          <div className="chat-answer-section">
            <h3>Applicable provisions</h3>
            <ul className="chat-citation-list">
              {turn.citations.map((c, i) => (
                <li key={c.clause_id} className="chat-citation">
                  <div className="chat-citation-head">
                    <span className="chat-citation-index">[{i + 1}]</span>
                    <span>
                      {c.document_title} &middot; clause {c.clause_number}
                    </span>
                    <span className={`chat-status chat-status-${c.status}`}>{c.status}</span>
                  </div>
                  <p className="chat-citation-text">{c.clause_text}</p>
                </li>
              ))}
            </ul>
          </div>
        )}

        {turn.applicableDocuments && (
          <DocumentList title="Source documents" documents={turn.applicableDocuments} />
        )}

        {turn.regulatoryHistory && (
          <DocumentList title="Regulatory history" documents={turn.regulatoryHistory} />
        )}

        {turn.confidence && (
          <p className="chat-confidence">
            Confidence: {Math.round(turn.confidence.overall * 100)}%
          </p>
        )}
      </div>
    </div>
  );
}

export function Chat() {
  const { user, logout } = useAuth();

  const [conversations, setConversations] = useState<Conversation[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [search, setSearch] = useState('');
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [draft, setDraft] = useState('');

  const [turns, setTurns] = useState<DisplayTurn[]>([]);
  const [turnsLoading, setTurnsLoading] = useState(false);
  const [submitting, setSubmitting] = useState(false);

  const [credentials, setCredentials] = useState<Credential[] | null>(null);
  const [selectedProvider, setSelectedProvider] = useState<string | null>(null);

  function reload() {
    listConversations()
      .then(setConversations)
      .catch((err) => setError(errorMessage(err)));
  }

  useEffect(reload, []);

  useEffect(() => {
    listCredentials()
      .then((creds) => {
        setCredentials(creds);
        const preferred = creds.find((c) => c.is_default) ?? creds[0];
        if (preferred) setSelectedProvider(preferred.provider);
      })
      .catch((err) => setError(errorMessage(err)));
  }, []);

  const selectedCredential = credentials?.find((c) => c.provider === selectedProvider) ?? null;

  async function handleTogglePin(conversation: Conversation) {
    setBusyId(conversation.conversation_id);
    try {
      await setConversationPinned(conversation.conversation_id, !conversation.pinned);
      reload();
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setBusyId(null);
    }
  }

  async function handleDelete(conversation: Conversation) {
    setBusyId(conversation.conversation_id);
    try {
      await deleteConversation(conversation.conversation_id);
      if (selectedId === conversation.conversation_id) handleNewQuery();
      reload();
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setBusyId(null);
    }
  }

  function handleNewQuery() {
    setSelectedId(null);
    setDraft('');
    setTurns([]);
    setError(null);
  }

  async function handleSelectConversation(conversation: Conversation) {
    setSelectedId(conversation.conversation_id);
    setDraft('');
    setError(null);
    setTurnsLoading(true);
    try {
      const detail = await getConversation(conversation.conversation_id);
      setTurns(
        detail.turns.map((t) => ({
          question: t.question,
          answer: t.answer,
        })),
      );
    } catch (err) {
      setError(errorMessage(err));
      setTurns([]);
    } finally {
      setTurnsLoading(false);
    }
  }

  async function handleSubmit() {
    const question = draft.trim();
    if (!question || submitting || !selectedCredential) return;

    setSubmitting(true);
    setError(null);
    try {
      const response = await submitQuery({
        query: question,
        model: { provider: selectedCredential.provider, model_id: selectedCredential.model_id },
        conversationId: selectedId,
      });
      setTurns((prev) => [
        ...prev,
        {
          question,
          answer: response.answer,
          citations: response.citations,
          applicableDocuments: response.applicable_documents,
          regulatoryHistory: response.regulatory_history,
          confidence: response.confidence,
        },
      ]);
      setDraft('');
      setSelectedId(response.conversation_id);
      reload();
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setSubmitting(false);
    }
  }

  function handleComposerKeyDown(e: KeyboardEvent<HTMLTextAreaElement>) {
    if (e.key === 'Enter' && !e.shiftKey) {
      e.preventDefault();
      handleSubmit();
    }
  }

  const filtered = (conversations ?? []).filter((c) =>
    (c.title ?? '').toLowerCase().includes(search.toLowerCase()),
  );

  return (
    <div className="chat-page">
      <aside className="chat-sidebar">
        <div className="chat-sidebar-header">
          <span className="chat-user-email">{user?.email}</span>
          <button type="button" className="chat-new-query" onClick={handleNewQuery}>
            New query
          </button>
        </div>

        <input
          type="search"
          className="chat-search"
          placeholder="Search conversations"
          value={search}
          onChange={(e) => setSearch(e.target.value)}
        />

        {conversations === null && !error && <p className="chat-muted">Loading...</p>}
        {conversations?.length === 0 && (
          <p className="chat-muted">No conversations yet. Start one below.</p>
        )}
        {conversations !== null && conversations.length > 0 && filtered.length === 0 && (
          <p className="chat-muted">No conversations match "{search}".</p>
        )}

        <ul className="chat-conversation-list">
          {filtered.map((c) => (
            <li
              key={c.conversation_id}
              className={`chat-conversation-row ${c.conversation_id === selectedId ? 'selected' : ''}`}
            >
              <button
                type="button"
                className="chat-conversation-title"
                onClick={() => handleSelectConversation(c)}
              >
                {c.pinned && <span className="chat-pin-marker">Pinned</span>}
                {c.title ?? 'Untitled conversation'}
              </button>
              <div className="chat-conversation-actions">
                <button
                  type="button"
                  disabled={busyId === c.conversation_id}
                  onClick={() => handleTogglePin(c)}
                >
                  {c.pinned ? 'Unpin' : 'Pin'}
                </button>
                <button
                  type="button"
                  disabled={busyId === c.conversation_id}
                  onClick={() => handleDelete(c)}
                >
                  Delete
                </button>
              </div>
            </li>
          ))}
        </ul>

        <div className="chat-sidebar-footer">
          <Link to="/settings">Settings</Link>
          <button type="button" onClick={() => logout()}>
            Log out
          </button>
        </div>
      </aside>

      <main className="chat-main">
        <div className="chat-conversation-view">
          {turns.length === 0 && !turnsLoading ? (
            <div className="chat-empty-state">
              <h1>What would you like to know?</h1>
              <div className="chat-suggestions">
                {SUGGESTIONS.map((s) => (
                  <button
                    type="button"
                    key={s}
                    className="chat-suggestion-chip"
                    onClick={() => setDraft(s)}
                  >
                    {s}
                  </button>
                ))}
              </div>
            </div>
          ) : (
            <div className="chat-transcript">
              {turnsLoading && <p className="chat-muted">Loading conversation...</p>}
              {turns.map((turn, i) => (
                <AnswerTurn key={i} turn={turn} />
              ))}
              {submitting && <p className="chat-muted">Thinking...</p>}
            </div>
          )}

          <div className="chat-composer">
            {credentials !== null && credentials.length === 0 && (
              <p className="chat-credential-warning">
                Add a model credential in <Link to="/settings">Settings</Link> to start asking
                questions.
              </p>
            )}

            {credentials !== null && credentials.length > 0 && (
              <div className="chat-model-row">
                <select
                  className="chat-model-select"
                  value={selectedProvider ?? ''}
                  onChange={(e) => setSelectedProvider(e.target.value)}
                >
                  {credentials.map((c) => (
                    <option key={c.provider} value={c.provider}>
                      {c.provider} &middot; {c.model_id}
                    </option>
                  ))}
                </select>
              </div>
            )}

            {error && <p className="chat-error">{error}</p>}

            <div className="chat-composer-row">
              <textarea
                className="chat-input"
                placeholder="Ask about a regulatory requirement..."
                value={draft}
                onChange={(e) => setDraft(e.target.value)}
                onKeyDown={handleComposerKeyDown}
                disabled={submitting || !selectedCredential}
              />
              <button
                type="button"
                className="chat-send"
                disabled={submitting || !draft.trim() || !selectedCredential}
                onClick={handleSubmit}
              >
                {submitting ? 'Sending...' : 'Send'}
              </button>
            </div>
          </div>
        </div>
      </main>
    </div>
  );
}
