import { useEffect, useRef, useState } from 'react';
import { ArrowUp, Square } from 'lucide-react';

interface Props {
  running: boolean;
  onSend: (text: string) => void;
  onStop: () => void;
}

export function Composer({ running, onSend, onStop }: Props) {
  const [text, setText] = useState('');
  const area = useRef<HTMLTextAreaElement>(null);

  useEffect(() => area.current?.focus(), []);
  useEffect(() => {
    if (!area.current) return;
    area.current.style.height = 'auto';
    area.current.style.height = `${Math.min(area.current.scrollHeight, 240)}px`;
  }, [text]);

  const send = () => {
    if (!text.trim() || running) return;
    onSend(text.trim());
    setText('');
  };

  return (
    <div className="flex items-end gap-2 rounded-3xl border bg-raised p-2 pl-5 shadow-sm focus-within:border-muted">
      <textarea
        ref={area}
        rows={1}
        value={text}
        aria-label="Message"
        placeholder="Ask anything"
        className="max-h-60 min-w-0 flex-1 resize-none bg-transparent py-2 outline-none placeholder:text-muted"
        onChange={(event) => setText(event.target.value)}
        onKeyDown={(event) => {
          // Enter also confirms text in Asian input methods. That must not send.
          if (event.key === 'Enter' && !event.shiftKey && !event.nativeEvent.isComposing) {
            event.preventDefault();
            send();
          }
        }}
      />
      {running ? (
        <button
          className="flex size-10 shrink-0 items-center justify-center rounded-full bg-text text-bg hover:opacity-85"
          aria-label="Stop"
          onClick={onStop}
        >
          <Square className="size-4 fill-current" />
        </button>
      ) : (
        <button
          className="flex size-10 shrink-0 items-center justify-center rounded-full bg-accent text-on-accent enabled:hover:opacity-90 disabled:bg-hover disabled:text-muted"
          aria-label="Send"
          disabled={!text.trim()}
          onClick={send}
        >
          <ArrowUp className="size-5" />
        </button>
      )}
    </div>
  );
}
