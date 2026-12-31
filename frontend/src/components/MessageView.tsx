import { useState, type ReactNode } from 'react';
import { Brain, Check, ChevronLeft, ChevronRight, Copy, Download, FileText, GitBranch, Pencil, RotateCcw, StepForward } from 'lucide-react';
import type { Message } from '@/types';
import { modelName } from '@/utils/format';
import { Markdown } from './Markdown';
import { RetryWith } from './RetryWith';
import { Steps } from './Steps';

export function Thinking({ text, active }: { text: string; active: boolean }) {
  return (
    <details className="group mb-3 text-sm text-muted">
      <summary className="flex cursor-pointer list-none items-center gap-1.5 select-none hover:text-text">
        <Brain className="size-4" />
        {active ? <span className="animate-pulse">Thinking</span> : 'Thought process'}
        <ChevronRight className="size-4 transition-transform group-open:rotate-90" />
      </summary>
      <div className="mt-2 ml-2 border-l-2 pl-4 leading-6 whitespace-pre-wrap">{text.trim()}</div>
    </details>
  );
}

interface Props {
  message: Message;
  chatId: number;
  busy: boolean;
  onEdit: (text: string) => Promise<boolean> | void;
  /** Set on the last reply only. */
  onRegenerate?: () => void;
  onRetryWith?: (model: string) => void;
  onContinue?: () => void;
  onBranch: () => void;
  onVersion: (version: number) => void;
}

export function MessageView({ message, chatId, busy, onEdit, onRegenerate, onRetryWith, onContinue, onBranch, onVersion }: Props) {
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

  const reply = message.role === 'assistant';
  if (draft !== null) {
    return (
      <div className="card p-4 focus-within:border-accent">
        <textarea
          autoFocus
          aria-label="Edit message"
          className="reading w-full resize-none bg-transparent outline-none"
          rows={Math.min(reply ? 24 : 12, Math.max(reply ? 6 : 0, draft.split('\n').length + 1))}
          value={draft}
          onChange={(event) => setDraft(event.target.value)}
        />
        <div className="flex items-center justify-end gap-2">
          <span className="mr-auto text-xs text-muted">{message.extra?.made_with ? 'Makes another picture from these words, in the same style.' : reply ? 'The model will take this as its own words.' : 'Later messages will be replaced.'}</span>
          <button className="btn-plain" onClick={() => setDraft(null)}>
            Cancel
          </button>
          <button
            className="btn-primary"
            disabled={!draft.trim() || busy}
            onClick={() => {
              void Promise.resolve(onEdit(draft.trim())).then((ok) => {
                if (ok !== false) setDraft(null);
              });
            }}
          >
            {message.extra?.made_with ? 'Make it' : reply ? 'Save' : 'Send'}
          </button>
        </div>
      </div>
    );
  }

  if (!reply) {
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
        <div className="max-w-[80%] bubble reading rounded-3xl rounded-br-lg bg-bubble px-5 py-2.5 break-words whitespace-pre-wrap">
          {message.content}
        </div>
        <div className="mt-1 -mb-4 flex opacity-0 group-focus-within:opacity-100 group-hover:opacity-100">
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

  const button = (label: string, icon: ReactNode, onClick: () => void) => (
    <button className="btn-icon" aria-label={label} title={label} disabled={busy} onClick={onClick}>
      {icon}
    </button>
  );
  const versions = message.extra?.versions ?? 1;
  const version = message.extra?.version ?? 0;
  const leftOut = message.extra?.left_out;
  const speed = message.extra?.tokens_per_second;
  const madeWith = message.extra?.made_with;
  const pictureUrl = `/api/chat/${chatId}/messages/${message.id}/pictures/0?v=${version}`;
  return (
    <div className="group">
      {message.thinking_content && <Thinking text={message.thinking_content} active={false} />}
      {message.extra?.steps && <Steps steps={message.extra.steps} />}
      {madeWith ? (
        <figure>
          <a href={pictureUrl} target="_blank" rel="noreferrer" title="Open in full size">
            <img
              className="max-h-[32rem] max-w-full rounded-2xl border"
              src={pictureUrl}
              alt={message.content}
            />
          </a>
          <figcaption className="mt-2 text-sm text-muted">{message.content}</figcaption>
        </figure>
      ) : (
        <Markdown>{message.content}</Markdown>
      )}
      {message.extra?.stopped && (
        <p className="mt-1 text-sm text-warn">
          {message.extra.stopped === 'stuck'
            ? 'The model repeated the same step, so the app stopped it. Try to ask in smaller parts, or use a larger model.'
            : 'The model took too many steps, so the app stopped it. Write "Go on" to let it continue.'}
        </p>
      )}
      <div className="mt-2 -ml-2 flex items-center">
        {versions > 1 && (
          <span className="mr-1 flex items-center text-xs text-muted">
            <button
              className="btn-icon w-6"
              aria-label="Previous version"
              title="Previous version"
              disabled={busy || version === 0}
              onClick={() => onVersion(version - 1)}
            >
              <ChevronLeft className="size-4" />
            </button>
            {version + 1}/{versions}
            <button
              className="btn-icon w-6"
              aria-label="Next version"
              title="Next version"
              disabled={busy || version === versions - 1}
              onClick={() => onVersion(version + 1)}
            >
              <ChevronRight className="size-4" />
            </button>
          </span>
        )}
        {copyButton}
        {madeWith && (
          <a
            className="btn-icon"
            aria-label="Save the picture"
            title="Save the picture"
            href={pictureUrl}
            download={message.extra?.files?.[0]?.name ?? 'picture.png'}
          >
            <Download className="size-4" />
          </a>
        )}
        {onRegenerate && button('Try again', <RotateCcw className="size-4" />, onRegenerate)}
        {onRetryWith && <RetryWith busy={busy} onChoose={onRetryWith} />}
        {onContinue && button('Continue this reply', <StepForward className="size-4" />, onContinue)}
        {message.content && (!madeWith || onRegenerate) && button(madeWith ? 'Edit the description' : 'Edit', <Pencil className="size-4" />, () => setDraft(message.content))}
        {button('Copy the chat up to here', <GitBranch className="size-4" />, onBranch)}
        <span className="ml-2 truncate text-xs text-muted">
          {madeWith ? `Made with ${madeWith}${message.extra?.style ? `, ${message.extra.style.name}` : ''}` : message.extra?.model && modelName(message.extra.model)}
          {speed ? `, ${speed.toFixed(1)} tokens per second` : ''}
          {message.extra?.edited && ', edited'}
        </span>
      </div>
      {message.extra?.cut && (
        <p className="mt-1 text-xs text-muted">
          This reply stopped at its length limit. {onContinue && 'You can continue it. '}The limit is in the model's settings, and a long
          chat leaves less room too.
        </p>
      )}
      {!!message.extra?.partly_read?.length && (
        <p className="mt-1 text-xs text-muted">
          The model read the parts of {message.extra.partly_read.join(', ')} that match your
          question, not everything.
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
