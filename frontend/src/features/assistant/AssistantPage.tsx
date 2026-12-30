import { useEffect, useMemo, useRef, useState } from 'react';
import {
  AlertTriangle,
  BookmarkPlus,
  Bot,
  CheckCheck,
  CheckCircle2,
  Copy,
  FileSearch,
  Info,
  Loader2,
  MessageSquare,
  ShieldCheck,
  Zap,
} from 'lucide-react';
import { useParams } from 'react-router-dom';
import { errorMessage } from '../../store/api/baseApi';
import {
  useCreateSchemaMutation,
  useGetSchemasQuery,
  useStructuralQueryMutation,
} from '../../store/api/assistantApi';
import type { StructuralQueryResponse } from '../../types/api';
import './AssistantPage.css';

const DEFAULT_SCHEMA = {
  type: 'array',
  items: {
    type: 'object',
    properties: {
      member: { type: 'string' },
      width: { type: 'number' },
      length: { type: 'number' },
      thickness: { type: 'number' },
    },
    required: ['member', 'width', 'length', 'thickness'],
  },
};

const EXAMPLE_PROMPTS = [
  'Give me the details of F1, F2 and F3',
  'List footing dimensions and thicknesses',
  'Show missing properties for foundation members',
];

type ChatTurn = {
  id: string;
  question: string;
  schemaLabel: string;
  loading: boolean;
  response?: StructuralQueryResponse;
  error?: string;
};

function countSchemaFields(definition: Record<string, unknown> | null): number {
  if (!definition) return 0;
  const items = definition.items;
  const target =
    items && typeof items === 'object' && !Array.isArray(items)
      ? (items as Record<string, unknown>)
      : definition;
  const props = target.properties;
  return props && typeof props === 'object' && !Array.isArray(props)
    ? Object.keys(props).length
    : 0;
}

function statusVariant(status: string): 'success' | 'warning' | 'error' | 'neutral' {
  const normalized = status.toLowerCase();
  if (normalized === 'supported' || normalized === 'completed' || normalized === 'verified') {
    return 'success';
  }
  if (normalized.includes('partial') || normalized.includes('missing') || normalized === 'pending') {
    return 'warning';
  }
  if (normalized.includes('fail') || normalized.includes('error') || normalized.includes('conflict') || normalized.includes('unsupported')) {
    return 'error';
  }
  return 'neutral';
}

export function AssistantPage() {
  const { projectId = '' } = useParams();
  const { data: schemas = [] } = useGetSchemasQuery(projectId);
  const [createSchema, createSchemaState] = useCreateSchemaMutation();
  const [query, queryState] = useStructuralQueryMutation();

  const [schemaId, setSchemaId] = useState('temporary');
  const [schemaText, setSchemaText] = useState(JSON.stringify(DEFAULT_SCHEMA, null, 2));
  const [schemaName, setSchemaName] = useState('Structural member details');
  const [message, setMessage] = useState('Give me the details of F1, F2 and F3');
  const [turns, setTurns] = useState<ChatTurn[]>([]);
  const [composerError, setComposerError] = useState('');
  const [saveFeedback, setSaveFeedback] = useState('');

  const streamEndRef = useRef<HTMLDivElement>(null);
  const feedbackTimerRef = useRef<number>();

  const selected = schemas.find((item) => item.id === schemaId);
  const isTemporary = schemaId === 'temporary';

  const parsedSchema = useMemo(() => {
    if (selected) {
      return { value: selected.schema_definition, valid: true as const };
    }
    try {
      const parsed = JSON.parse(schemaText);
      if (parsed && typeof parsed === 'object' && !Array.isArray(parsed)) {
        return { value: parsed as Record<string, unknown>, valid: true as const };
      }
      return { value: null, valid: false as const };
    } catch {
      return { value: null, valid: false as const };
    }
  }, [selected, schemaText]);

  const fieldCount = countSchemaFields(parsedSchema.value);
  const latestResponse = [...turns].reverse().find((turn) => turn.response)?.response;

  useEffect(() => {
    if (turns.length > 0) {
      streamEndRef.current?.scrollIntoView({ behavior: 'smooth', block: 'end' });
    }
  }, [turns]);

  useEffect(() => {
    return () => {
      if (feedbackTimerRef.current) window.clearTimeout(feedbackTimerRef.current);
    };
  }, []);

  const handleSchemaChange = (nextId: string) => {
    setSchemaId(nextId);
    setComposerError('');
    setSaveFeedback('');
    const saved = schemas.find((item) => item.id === nextId);
    if (saved) {
      setSchemaText(JSON.stringify(saved.schema_definition, null, 2));
    }
  };

  const saveSchema = async () => {
    setComposerError('');
    setSaveFeedback('');
    if (!parsedSchema.valid || !parsedSchema.value) {
      setComposerError('Please provide a valid JSON object schema before saving.');
      return;
    }
    if (!schemaName.trim()) {
      setComposerError('Please enter a schema name before saving.');
      return;
    }
    try {
      await createSchema({
        projectId,
        payload: { name: schemaName.trim(), schema_definition: parsedSchema.value },
      }).unwrap();
      setSaveFeedback('Schema saved to project.');
      if (feedbackTimerRef.current) window.clearTimeout(feedbackTimerRef.current);
      feedbackTimerRef.current = window.setTimeout(() => setSaveFeedback(''), 2500);
    } catch (reason) {
      setComposerError(errorMessage(reason));
    }
  };

  const runQuery = async (event?: React.FormEvent) => {
    event?.preventDefault();
    const trimmed = message.trim();
    if (!trimmed || queryState.isLoading) return;

    setComposerError('');
    if (!parsedSchema.valid || !parsedSchema.value) {
      setComposerError('Fix the JSON Schema syntax on the left before running a query.');
      return;
    }

    const turnId = `${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;
    const activeSchemaLabel = selected ? selected.name : schemaName.trim() || 'Temporary schema';

    setTurns((prev) => [
      ...prev,
      { id: turnId, question: trimmed, schemaLabel: activeSchemaLabel, loading: true },
    ]);

    try {
      const response = await query({
        projectId,
        message: trimmed,
        ...(selected ? { schema_id: selected.id } : { schema_definition: parsedSchema.value }),
      }).unwrap();
      setTurns((prev) =>
        prev.map((turn) => (turn.id === turnId ? { ...turn, loading: false, response } : turn)),
      );
    } catch (reason) {
      const errMsg = errorMessage(reason);
      setTurns((prev) =>
        prev.map((turn) => (turn.id === turnId ? { ...turn, loading: false, error: errMsg } : turn)),
      );
    }
  };

  const headerStatus = latestResponse?.status;
  const headerVariant = headerStatus ? statusVariant(headerStatus) : 'neutral';

  return (
    <div className="asst-page">
      {/* Page Header */}
      <section className="asst-header">
        <div className="asst-header-copy">
          <p className="asst-eyebrow">PROJECT / ASSISTANT</p>
          <h1 className="asst-title">Structural intelligence workspace</h1>
          <p className="asst-subtitle">
            Configure your output schema on the left, then chat for source-grounded member data on the right.
          </p>
        </div>
        <div className="asst-mode-pill">
          <ShieldCheck size={16} aria-hidden="true" />
          <span>Source-grounded mode</span>
        </div>
      </section>

      {/* Side-by-Side Workspace Grid */}
      <div className="asst-grid">
        {/* Left Column: Output Schema & Evidence Rules */}
        <aside className="asst-left">
          <article className="asst-card">
            <header className="asst-card-head">
              <div>
                <h2>Output schema</h2>
                <p className="asst-card-desc">
                  Define fields to extract. Unsupported values remain null.
                </p>
              </div>
              <span className="asst-badge-mono">
                {fieldCount} {fieldCount === 1 ? 'field' : 'fields'}
              </span>
            </header>

            <div className="asst-fields">
              <label className="asst-field">
                <span className="asst-label">Schema template</span>
                <select
                  className="asst-select"
                  value={schemaId}
                  onChange={(event) => handleSchemaChange(event.target.value)}
                >
                  <option value="temporary">Temporary schema</option>
                  {schemas.map((schema) => (
                    <option key={schema.id} value={schema.id}>
                      {schema.name} · v{schema.version}
                    </option>
                  ))}
                </select>
              </label>

              {isTemporary && (
                <label className="asst-field">
                  <span className="asst-label">Schema name for saving</span>
                  <input
                    type="text"
                    className="asst-input"
                    value={schemaName}
                    onChange={(event) => setSchemaName(event.target.value)}
                    placeholder="Enter schema name"
                  />
                </label>
              )}

              <div className="asst-field">
                <div className="asst-field-row">
                  <label htmlFor="assistant-json-schema" className="asst-label">
                    JSON Schema
                  </label>
                  <span className={`asst-validity ${parsedSchema.valid ? 'valid' : 'invalid'}`}>
                    {parsedSchema.valid ? 'Valid JSON' : 'Invalid JSON'}
                  </span>
                </div>
                <textarea
                  id="assistant-json-schema"
                  className={`asst-textarea asst-schema-editor${parsedSchema.valid ? '' : ' has-error'}`}
                  rows={11}
                  value={selected ? JSON.stringify(selected.schema_definition, null, 2) : schemaText}
                  readOnly={!isTemporary}
                  onChange={(event) => {
                    setSchemaText(event.target.value);
                    setSaveFeedback('');
                  }}
                />
              </div>
            </div>

            {isTemporary && (
              <footer className="asst-card-footer">
                {saveFeedback && (
                  <p className="asst-save-feedback" role="status">
                    {saveFeedback}
                  </p>
                )}
                <button
                  type="button"
                  className="asst-btn asst-btn--secondary asst-btn--end"
                  disabled={createSchemaState.isLoading || !parsedSchema.valid}
                  onClick={saveSchema}
                >
                  <BookmarkPlus size={16} aria-hidden="true" />
                  <span>{createSchemaState.isLoading ? 'Saving…' : 'Save schema to project'}</span>
                </button>
              </footer>
            )}
          </article>

          <article className="asst-card">
            <header className="asst-card-head asst-card-head--compact">
              <h2>Evidence rules</h2>
              <span className="asst-card-note">Traceable output only</span>
            </header>
            <ul className="asst-rules">
              <li className="asst-rule">
                <CheckCircle2 size={17} aria-hidden="true" />
                <span>Each returned value is derived from project evidence.</span>
              </li>
              <li className="asst-rule">
                <CheckCircle2 size={17} aria-hidden="true" />
                <span>Missing fields are returned as null instead of guessed.</span>
              </li>
              <li className="asst-rule">
                <CheckCircle2 size={17} aria-hidden="true" />
                <span>Open evidence citations to inspect document and page references.</span>
              </li>
            </ul>
          </article>
        </aside>

        {/* Right Column: Structural Query Chat & Results */}
        <section className="asst-right">
          <article className="asst-chat-card">
            <header className="asst-chat-head">
              <div className="asst-chat-head-left">
                <span className="asst-chat-icon" aria-hidden="true">
                  <MessageSquare size={19} />
                </span>
                <div>
                  <h2>Structural query chat</h2>
                  <p className="asst-query-id">
                    {latestResponse
                      ? `Query ${latestResponse.query_id}`
                      : 'Ready for source-grounded extraction'}
                  </p>
                </div>
              </div>
              <span className={`asst-status-pill asst-status-pill--${headerVariant}`}>
                {headerVariant === 'success' ? (
                  <CheckCircle2 size={14} aria-hidden="true" />
                ) : headerVariant === 'error' ? (
                  <AlertTriangle size={14} aria-hidden="true" />
                ) : (
                  <Info size={14} aria-hidden="true" />
                )}
                <span>{headerStatus || 'awaiting_query'}</span>
              </span>
            </header>

            <div className="asst-stream">
              {turns.length === 0 ? (
                <div className="asst-empty">
                  <span className="asst-empty-icon" aria-hidden="true">
                    <Bot size={24} />
                  </span>
                  <h3>Ask for source-grounded member data</h3>
                  <p>
                    Results are structured using your active JSON schema on the left. Unsupported or missing fields stay null.
                  </p>
                  <div className="asst-prompt-chips">
                    {EXAMPLE_PROMPTS.map((prompt) => (
                      <button
                        type="button"
                        key={prompt}
                        className="asst-chip"
                        onClick={() => setMessage(prompt)}
                      >
                        {prompt}
                      </button>
                    ))}
                  </div>
                </div>
              ) : (
                turns.map((turn) => (
                  <div className="asst-turn" key={turn.id}>
                    <div className="asst-msg-user">
                      <span className="asst-msg-role">You</span>
                      <div className="asst-user-bubble">
                        <p>{turn.question}</p>
                      </div>
                    </div>

                    <div className="asst-msg-bot">
                      <div className="asst-bot-meta">
                        <span className="asst-bot-avatar" aria-hidden="true">
                          <Bot size={14} />
                        </span>
                        <span className="asst-msg-role asst-msg-role--brand">EI Assistant</span>
                      </div>

                      <div className="asst-bot-card">
                        {turn.loading ? (
                          <div className="asst-loading">
                            <Loader2 size={16} className="spin" aria-hidden="true" />
                            <span>Retrieving project evidence…</span>
                          </div>
                        ) : turn.error ? (
                          <div className="asst-notice asst-notice--error">
                            <AlertTriangle size={16} aria-hidden="true" />
                            <span>{turn.error}</span>
                          </div>
                        ) : turn.response ? (
                          <StructuralResult
                            result={turn.response}
                            schemaLabel={turn.schemaLabel}
                          />
                        ) : null}
                      </div>
                    </div>
                  </div>
                ))
              )}
              <div ref={streamEndRef} />
            </div>

            <form className="asst-composer" onSubmit={runQuery}>
              {composerError && (
                <div className="asst-notice asst-notice--error" role="alert">
                  <AlertTriangle size={15} aria-hidden="true" />
                  <span>{composerError}</span>
                </div>
              )}

              <label className="asst-field">
                <span className="asst-sr-only">Question</span>
                <textarea
                  className="asst-textarea asst-composer-input"
                  rows={2}
                  value={message}
                  onChange={(event) => setMessage(event.target.value)}
                  onKeyDown={(event) => {
                    if ((event.metaKey || event.ctrlKey) && event.key === 'Enter') {
                      event.preventDefault();
                      runQuery();
                    }
                  }}
                  placeholder="Ask a follow-up or query another structural member..."
                />
              </label>

              <div className="asst-composer-bar">
                <p className="asst-composer-hint">
                  Answers follow the active JSON schema on the left.
                </p>
                <button
                  type="submit"
                  className="asst-btn asst-btn--primary"
                  disabled={queryState.isLoading || !message.trim()}
                >
                  <Zap size={16} aria-hidden="true" />
                  <span>
                    {queryState.isLoading ? 'Retrieving evidence…' : 'Run structural query'}
                  </span>
                </button>
              </div>
            </form>
          </article>
        </section>
      </div>
    </div>
  );
}

function StructuralResult({
  result,
  schemaLabel,
}: {
  result: StructuralQueryResponse;
  schemaLabel: string;
}) {
  const [copied, setCopied] = useState(false);

  const isArray = Array.isArray(result.data);
  const isObject =
    result.data !== null && typeof result.data === 'object' && !Array.isArray(result.data);
  const rows: Array<Record<string, unknown>> = isArray
    ? (result.data as Array<Record<string, unknown>>)
    : isObject
      ? [result.data as Record<string, unknown>]
      : [];
  const columns = Array.from(new Set(rows.flatMap((row) => Object.keys(row || {}))));
  const responseDataJson = JSON.stringify(result.data, null, 2) ?? 'null';

  const copyResponseData = async () => {
    try {
      await navigator.clipboard.writeText(responseDataJson);
    } catch {
      // Clipboard API may be unavailable in non-HTTPS contexts
    }
    setCopied(true);
    window.setTimeout(() => setCopied(false), 1800);
  };

  return (
    <>
      <p className="asst-summary">
        Extracted{' '}
        <span className="asst-mono-inline">
          {rows.length} {rows.length === 1 ? 'record' : 'records'}
        </span>{' '}
        using <strong>{schemaLabel}</strong>.
      </p>

      {columns.length > 0 && (
        <div className="asst-table-wrap">
          <table className="asst-table">
            <thead>
              <tr>
                {columns.map((column) => (
                  <th scope="col" key={column}>
                    {column.replaceAll('_', ' ')}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {rows.map((row, rowIndex) => (
                <tr key={rowIndex}>
                  {columns.map((column, colIndex) => {
                    const value = row?.[column];
                    if (value === null || value === undefined) {
                      return (
                        <td key={column}>
                          <span className="asst-cell-null">null</span>
                        </td>
                      );
                    }
                    if (typeof value === 'number') {
                      return (
                        <td key={column} className="asst-cell-mono">
                          {value}
                        </td>
                      );
                    }
                    if (typeof value === 'object') {
                      return (
                        <td key={column} className="asst-cell-mono">
                          {JSON.stringify(value)}
                        </td>
                      );
                    }
                    return (
                      <td key={column} className={colIndex === 0 ? 'asst-cell-primary' : undefined}>
                        {String(value)}
                      </td>
                    );
                  })}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      <section className="asst-json-block">
        <div className="asst-json-head">
          <div>
            <h3>JSON response data</h3>
            <p>Copy the exact structured data returned by the assistant.</p>
          </div>
          <button
            type="button"
            className="asst-btn asst-btn--ghost"
            onClick={copyResponseData}
          >
            {copied ? <CheckCheck size={15} aria-hidden="true" /> : <Copy size={15} aria-hidden="true" />}
            <span>{copied ? 'Copied' : 'Copy JSON'}</span>
          </button>
        </div>
        <pre className="asst-json-pre">{responseDataJson}</pre>
      </section>

      <section className="asst-evidence">
        <div className="asst-evidence-head">
          <h3>Supporting evidence</h3>
          <span className="asst-badge-mono">{result.evidence.length}</span>
        </div>

        {result.evidence.length > 0 ? (
          result.evidence.map((item, index) => (
            <details
              className="asst-source-detail"
              key={String(item.evidence_id ?? index)}
            >
              <summary>
                <FileSearch size={14} aria-hidden="true" />
                <span>
                  {String(item.source_type || 'source')} · {JSON.stringify(item.location || {})}
                </span>
              </summary>
              <p>{String(item.source_text || 'Evidence text unavailable.')}</p>
            </details>
          ))
        ) : (
          <div className="asst-notice asst-notice--info">
            <Info size={15} aria-hidden="true" />
            <span>No supporting evidence was found.</span>
          </div>
        )}

        {result.missing_fields.length > 0 && (
          <div className="asst-notice asst-notice--warning">
            <Info size={15} aria-hidden="true" />
            <span>Missing fields were kept as null because no supporting evidence was found.</span>
          </div>
        )}

        {result.conflicts?.length > 0 && (
          <div className="asst-notice asst-notice--error">
            <AlertTriangle size={15} aria-hidden="true" />
            <span>
              {result.conflicts.length}{' '}
              {result.conflicts.length === 1 ? 'conflict was' : 'conflicts were'} detected in project evidence. Review source citations before relying on these values.
            </span>
          </div>
        )}
      </section>
    </>
  );
}
