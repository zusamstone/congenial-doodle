import { useState } from 'react';
import { Check, ChevronRight, Copy, FileText, Pencil, RotateCcw } from 'lucide-react';
import type { Message } from '@/types';
import { modelName } from '@/utils/format';
import { Markdown } from './Markdown';

export function Thinking({ text, active }: { text: string; active: boolean }) {
  return (
    <details className="group mb-3 text-sm text-muted">
      <summary className="flex cursor-pointer list-none items-center gap-1 select-none hover:text-text">
        <ChevronRight className="size-4 transition-transform group-open:rotate-90" />
        {active ? <span className="animate-pulse">Thinking</span> : 'Thought process'}
      </summary>
      <div className="mt-2 ml-2 border-l-2 pl-4 leading-6 whitespace-pre-wrap">{text.trim()}</div>
    </details>
  );
}

interface Props {
  message: Message;
  chatId: number;
  busy: boolean;
  onEdit: (text: string) => void;
  /** Set on the last reply only. */
  onRegenerate?: () => void;
}

export function MessageView({ message, chatId, busy, onEdit, onRegenerate }: Props) {
  const [copied, setCopied] = useState(false);
  const [draft, setDraft] = useState<string | null>(null);
  const copy = async () => {
    await navigator.clipboard.writeText(message.content);
    setCopied(true);
    setTimeout(() => setCopied(false), 1500);
  };
  const copyButton = (
    <button className="btn-icon" aria-label={copied ? 'Copied' : 'Copy'} title="Copy" onClick={() => void copy()}>
      {copied ? <Check className="size-4" /> : <Copy className="size-4" />}
    </button>
  );

  if (message.role === 'user') {
    if (draft !== null) {
      return (
        <div className="rounded-3xl border bg-raised p-4">
          <textarea
            autoFocus
            aria-label="Edit message"
            className="w-full resize-none bg-transparent outline-none"
            rows={Math.min(12, draft.split('\n').length + 1)}
            value={draft}
            onChange={(event) => setDraft(event.target.value)}
          />
          <div className="flex items-center justify-end gap-2">
            <span className="mr-auto text-xs text-muted">Later messages will be replaced.</span>
            <button className="btn-plain" onClick={() => setDraft(null)}>
              Cancel
            </button>
            <button
              className="btn-primary"
              disabled={!draft.trim() || busy}
              onClick={() => {
                onEdit(draft.trim());
                setDraft(null);
              }}
            >
              Send
            </button>
          </div>
        </div>
      );
    }
    return (
      <div className="group flex flex-col items-end">
        {message.extra?.files && (
          <ul className="mb-1.5 flex max-w-[80%] flex-wrap justify-end gap-1.5" aria-label="Attached files">
            {message.extra.files.map((file, index) => file.picture ? (
              <li key={index}>
                <img
                  className="max-h-60 max-w-full rounded-xl border"
                  src={`/api/chat/${chatId}/messages/${message.id}/pictures/${index}`}
                  alt={file.name}
                />
              </li>
            ) : (
              <li key={index} className="flex min-w-0 items-center gap-1.5 rounded-lg border bg-raised px-2.5 py-1 text-xs">
                <FileText className="size-3.5 shrink-0 text-muted" />
                <span className="truncate">{file.name}</span>
              </li>
            ))}
          </ul>
        )}
        <div className="max-w-[80%] rounded-3xl bg-panel px-5 py-2.5 leading-7 break-words whitespace-pre-wrap">
          {message.content}
        </div>
        <div className="mt-1 flex opacity-0 group-focus-within:opacity-100 group-hover:opacity-100">
          {copyButton}
          <button
            className="btn-icon"
            aria-label="Edit"
            title="Edit"
            disabled={busy}
            onClick={() => setDraft(message.content)}
          >
            <Pencil className="size-4" />
          </button>
        </div>
      </div>
    );
  }

  const leftOut = message.extra?.left_out;
  const speed = message.extra?.tokens_per_second;
  return (
    <div className="group">
      {message.thinking_content && <Thinking text={message.thinking_content} active={false} />}
      <Markdown>{message.content}</Markdown>
      <div className="mt-1 -ml-2 flex items-center">
        {copyButton}
        {onRegenerate && (
          <button className="btn-icon" aria-label="Try again" title="Try again" disabled={busy} onClick={onRegenerate}>
            <RotateCcw className="size-4" />
          </button>
        )}
        <span className="ml-2 truncate text-xs text-muted">
          {message.extra?.model && modelName(message.extra.model)}
          {speed ? `, ${speed.toFixed(1)} tokens per second` : ''}
        </span>
      </div>
      {message.extra?.cut && (
        <p className="mt-1 text-xs text-muted">
          This reply stopped at its length limit. The limit is in the model's settings, and a long
          chat leaves less room too.
        </p>
      )}
      {!!leftOut && (
        <p className="mt-1 text-xs text-muted">
          This chat is longer than the model can look back on, so it didn't see the oldest{' '}
          {leftOut === 1 ? 'message' : `${leftOut} messages`}. A longer conversation length in the
          model's settings helps.
        </p>
      )}
    </div>
  );
}
