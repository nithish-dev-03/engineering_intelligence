import { useEffect, useRef, useState } from 'react';
import { Bot, Check, Copy, FileSearch, Send } from 'lucide-react';
import { useParams } from 'react-router-dom';
import { PageHeader } from '../../components/shared/PageHeader';
import { useAssistantChatMutation } from '../../store/api/assistantApi';
import { errorMessage } from '../../store/api/baseApi';
import { EvidenceBadge } from '../../components/shared/StatusBadge';
import { MarkdownContent } from '../../components/shared/MarkdownContent';

type Source = { evidence_id: string; source_type: string; location: Record<string, unknown>; location_label?: string; excerpt?: string; original_text?: string; attributes?: Record<string, unknown>; status: never };
type Message = { id: string; role: 'user' | 'assistant'; text: string; verified?: boolean; sources?: Source[] };
const prompts = ['Get F3 details', 'Find footing dimensions', 'Compare F1 and F2', 'Show missing information', 'Show the source for F3 thickness', 'Inspect available CAD information'];

export function AssistantPage() {
  const { projectId = '' } = useParams();
  const [messages, setMessages] = useState<Message[]>([]);
  const [input, setInput] = useState('');
  const [send, state] = useAssistantChatMutation();
  const end = useRef<HTMLDivElement>(null);

  useEffect(() => end.current?.scrollIntoView({ behavior: 'smooth' }), [messages, state.isLoading]);

  const submit = async (text = input) => {
    if (!text.trim() || state.isLoading) return;
    const question = text.trim();
    setMessages((current) => [...current, { id: crypto.randomUUID(), role: 'user', text: question }]);
    setInput('');
    try {
      const response = await send({ projectId, message: question }).unwrap();
      setMessages((current) => [...current, { id: crypto.randomUUID(), role: 'assistant', text: response.answer, verified: response.verified, sources: response.sources as Source[] }]);
    } catch (error) {
      setMessages((current) => [...current, { id: crypto.randomUUID(), role: 'assistant', text: errorMessage(error) }]);
    }
  };

  return <>
    <PageHeader eyebrow="PROJECT / ASSISTANT" title="Engineering assistant" description="Ask about this project. Answers are constrained to evidence returned by the backend." />
    <div className="assistant-layout">
      <section className="panel chat-panel">
        <div className="chat-messages">
          {messages.length === 0 ? <div className="chat-empty"><div className="assistant-mark"><Bot size={25} /></div><h2>Investigate your project</h2><p>Start with a source-grounded question. The assistant will say when evidence is insufficient.</p><div className="prompt-grid">{prompts.map((prompt) => <button key={prompt} onClick={() => submit(prompt)}>{prompt}</button>)}</div></div> : messages.map((message) => <div className={`message ${message.role}`} key={message.id}>
            <div className="message-avatar">{message.role === 'assistant' ? <Bot size={15} /> : 'You'}</div>
            <div className="message-body">{message.role === 'assistant' ? <MarkdownContent content={message.text} /> : <p>{message.text}</p>}{message.role === 'assistant' && message.verified !== undefined && <div className="message-meta">
              <span className={message.verified ? 'verified' : 'unverified'}>{message.verified ? <Check size={13} /> : null}{message.verified ? 'Evidence found' : 'Not verified'}</span>
              {message.sources?.map((source) => <details key={source.evidence_id} className="source-detail"><summary><FileSearch size={13} />Source: {source.location_label || source.source_type}</summary><EvidenceBadge status={source.status} /><p>{source.excerpt || source.original_text || 'Evidence excerpt unavailable.'}</p>{source.attributes && Object.keys(source.attributes).length > 0 && <pre className="source-attributes">{JSON.stringify(source.attributes, null, 2)}</pre>}<small>{source.source_type} · {JSON.stringify(source.location)}</small></details>)}
            </div>}</div>
          </div>)}
          {state.isLoading && <div className="message assistant"><div className="message-avatar"><Bot size={15} /></div><div className="typing">Searching project evidence…</div></div>}
          <div ref={end} />
        </div>
        <form className="composer" onSubmit={(event) => { event.preventDefault(); submit(); }}><textarea value={input} onChange={(event) => setInput(event.target.value)} onKeyDown={(event) => { if (event.key === 'Enter' && !event.shiftKey) { event.preventDefault(); submit(); } }} placeholder="Ask about an uploaded document or member…" rows={2} aria-label="Assistant question" /><button className="button primary" disabled={!input.trim() || state.isLoading}><Send size={16} /><span>Send</span></button></form>
      </section>
      <aside className="panel context-panel"><div className="panel-head"><div><h2>Investigation notes</h2><p className="muted">Project-scoped context</p></div></div><div className="context-note"><Check size={16} /><span>Responses retain readable source excerpts when available.</span></div><div className="context-note"><Check size={16} /><span>Unverified values are never presented as approved engineering data.</span></div><div className="context-note"><Copy size={16} /><span>Conversation state is temporary until persistent conversations are added to the backend.</span></div></aside>
    </div>
  </>;
}
