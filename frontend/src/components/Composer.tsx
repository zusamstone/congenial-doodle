import { useEffect, useRef, useState } from 'react';
import {
  ArrowUp, Code, FileText, Image as ImageIcon, Lightbulb, LoaderCircle, Paperclip, PenLine, Square, Telescope, X,
} from 'lucide-react';
import clsx from 'clsx';
import { Link } from 'react-router-dom';
import { useApp, type Unsent } from '@/state/app';
import type { AttachedFile, ImageAppState } from '@/types';
import { api, errorText, readFile } from '@/utils/api';
import { describeContext } from '@/utils/format';

/** Beginnings of a message, for someone who doesn't know what to ask yet. */
const STARTERS = [
  { label: 'Write', icon: PenLine, text: 'Help me write ' },
  { label: 'Explain', icon: Telescope, text: 'Explain in simple words how ' },
  { label: 'Code', icon: Code, text: 'Write code that ' },
  { label: 'Ideas', icon: Lightbulb, text: 'Give me ten ideas for ' },
];

interface Props {
  starters?: boolean;
  running: boolean;
  /** What writes the next reply. */
  model: string | null;
  /** Comes back into the field, so that it doesn't have to be written again. */
  unsent?: Unsent | null;
  onSend: (text: string, files: AttachedFile[], picture: boolean) => void;
  onStop: () => void;
}

export function Composer({ starters = false, running, model, unsent = null, onSend, onStop }: Props) {
  const { engine } = useApp();
  const [text, setText] = useState(unsent?.text ?? '');
  const [files, setFiles] = useState<AttachedFile[]>(unsent?.files ?? []);
  /** Whether the message asks the image app for a picture. */
  const [picture, setPicture] = useState(unsent?.picture ?? false);
  const [imageApp, setImageApp] = useState<ImageAppState | null>(null);
  const [seen, setSeen] = useState(unsent);
  if (unsent !== seen) {
    setSeen(unsent);
    if (unsent && !text && !files.length) {
      setText(unsent.text);
      setFiles(unsent.files);
      setPicture(unsent.picture ?? false);
    }
  }
  const [reading, setReading] = useState(0);
  const [problem, setProblem] = useState<string | null>(null);
  const [dragging, setDragging] = useState(false);
  const area = useRef<HTMLTextAreaElement>(null);
  const picker = useRef<HTMLInputElement>(null);

  useEffect(() => area.current?.focus(), []);
  useEffect(() => {
    if (!area.current) return;
    area.current.style.height = 'auto';
    area.current.style.height = `${Math.min(area.current.scrollHeight, 240)}px`;
  }, [text]);

  // It may have been opened or closed since the last time.
  useEffect(() => {
    if (!picture) return;
    let current = true;
    const look = () =>
      api
        .get<ImageAppState>('/images/')
        .then((state) => current && setImageApp(state))
        .catch(() => undefined);
    void look();
    const timer = window.setInterval(look, 5000);
    return () => {
      current = false;
      window.clearInterval(timer);
    };
  }, [picture]);

  const attach = async (chosen: File[]) => {
    setProblem(null);
    setReading((count) => count + chosen.length);
    for (const file of chosen) {
      try {
        const read = await readFile(file);
        setFiles((all) => [...all, read]);
      } catch (error) {
        setProblem(`${file.name}: ${errorText(error)}`);
      } finally {
        setReading((count) => count - 1);
      }
    }
    area.current?.focus();
  };

  const ready =
    text.trim() !== '' && !running && reading === 0 &&
    (!picture || (imageApp?.connected === true && files.length === 0));
  const send = () => {
    if (!ready) return;
    onSend(text.trim(), files, picture);
    setText('');
    setFiles([]);
    setPicture(false); // Each picture is asked for, or a normal question would become one
    setProblem(null);
  };

  // Another app may have loaded a different model, which says nothing about this chat.
  const loaded = engine?.status === 'ready' && engine.model === model ? engine : null;
  const tokens = files.reduce((sum, file) => sum + file.tokens, 0);
  const blind =
    !picture && loaded && !loaded.sees_pictures && files.some((file) => file.picture);
  // The backend decides this exactly, and says so with the reply.
  const tooLong = loaded?.context && tokens > loaded.context * 0.5 ? loaded.context : null;

  const box = (
    <div
      className={clsx(
        'rounded-3xl border bg-raised shadow-sm transition-colors focus-within:border-accent',
        dragging && 'border-accent ring-2 ring-accent/40',
      )}
      onDragOver={(event) => {
        if (!event.dataTransfer.types.includes('Files')) return;
        event.preventDefault();
        setDragging(true);
      }}
      onDragLeave={() => setDragging(false)}
      onDrop={(event) => {
        if (!event.dataTransfer.files.length) return;
        event.preventDefault();
        setDragging(false);
        void attach([...event.dataTransfer.files]);
      }}
    >
      {(files.length > 0 || reading > 0) && (
        <ul className="flex flex-wrap gap-1.5 px-4 pt-3" aria-label="Files to send">
          {files.map((file, index) => (
            <li key={index} className="flex max-w-60 items-center gap-1.5 rounded-lg border bg-bg py-1 pr-1 pl-2.5 text-xs">
              {file.picture ? (
                <img src={file.picture} alt="" className="size-8 rounded object-cover" />
              ) : (
                <FileText className="size-3.5 shrink-0 text-muted" />
              )}
              <span className="truncate" title={file.name}>
                {file.name}
              </span>
              <button
                className="rounded p-0.5 text-muted hover:bg-hover hover:text-text"
                aria-label={`Remove ${file.name}`}
                onClick={() => setFiles((all) => all.filter((_, at) => at !== index))}
              >
                <X className="size-3.5" />
              </button>
            </li>
          ))}
          {reading > 0 && (
            <li className="flex items-center gap-1.5 px-1 text-xs text-muted" role="status">
              <LoaderCircle className="size-3.5 animate-spin" /> Reading
            </li>
          )}
        </ul>
      )}
      {problem && (
        <p role="alert" className="px-5 pt-2 text-xs text-bad">
          {problem}
        </p>
      )}
      {blind && (
        <p role="status" className="px-5 pt-2 text-xs text-warn">
          The loaded model can't see pictures, or that is off in its settings. In Find models, the
          ones that can say "pictures" in their details.
        </p>
      )}
      {tooLong && (
        <p role="status" className="px-5 pt-2 text-xs text-muted">
          These files are {describeContext(tokens)} long, and the model can look back on{' '}
          {describeContext(tooLong)}. It will read the parts that match each question. For questions
          about the whole text, choose a longer conversation length in the model's settings.
        </p>
      )}
      {picture && files.length > 0 && (
        <p role="status" className="px-5 pt-2 text-xs text-warn">
          Files can't go along with a picture yet. Remove them, or turn off the picture button.
        </p>
      )}
      {picture && imageApp && !imageApp.connected && (
        <p role="status" className="px-5 pt-2 text-xs text-warn">
          {imageApp.problem ?? 'Pictures come from an image app on this PC, such as ComfyUI or Forge.'}{' '}
          <Link className="underline" to="/settings#pictures">
            {imageApp.problem ? 'Picture settings' : 'Connect one'}
          </Link>
        </p>
      )}
      {picture && imageApp?.note && (
        <p role="status" className="px-5 pt-2 text-xs text-muted">{imageApp.note}</p>
      )}
      <div className="flex items-end gap-1 p-2">
        <button
          className="btn-icon size-10 shrink-0"
          aria-label="Attach files"
          title="Attach pictures, text, code, PDF or Word files. You can also drop them here."
          onClick={() => picker.current?.click()}
        >
          <Paperclip className="size-4.5" />
        </button>
        <button
          className={clsx('btn-icon size-10 shrink-0', picture && 'bg-accent/15 text-accent')}
          aria-label="Make a picture"
          aria-pressed={picture}
          title="Make a picture with your image app"
          onClick={() => {
            setPicture(!picture);
            area.current?.focus();
          }}
        >
          <ImageIcon className="size-4.5" />
        </button>
        <input
          ref={picker}
          type="file"
          multiple
          hidden
          aria-label="Files"
          onChange={(event) => {
            void attach([...(event.target.files ?? [])]);
            // So that the same file can be chosen again after removing it.
            event.target.value = '';
          }}
        />
        <textarea
          ref={area}
          rows={1}
          value={text}
          aria-label="Message"
          placeholder={picture ? 'Describe a picture' : files.length > 0 ? 'Ask about your files' : 'Ask anything'}
          className="max-h-60 min-w-0 flex-1 resize-none bg-transparent py-2 outline-none"
          onChange={(event) => setText(event.target.value)}
          onPaste={(event) => {
            // Copied text can come with a picture of itself. The text is what's wanted.
            if (event.clipboardData.files.length && !event.clipboardData.getData('text')) {
              event.preventDefault();
              void attach([...event.clipboardData.files]);
            }
          }}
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
            disabled={!ready}
            onClick={send}
          >
            <ArrowUp className="size-5" />
          </button>
        )}
      </div>
    </div>
  );
  return (
    <>
      {box}
      {starters && (
        <div className={clsx('mt-4 flex flex-wrap justify-center gap-2', (text || files.length > 0) && 'invisible')}>
          {STARTERS.map(({ label, icon: Icon, text: beginning }) => (
            <button
              key={label}
              className="btn-plain rounded-full font-normal"
              onClick={() => {
                setText(beginning);
                area.current?.focus();
              }}
            >
              <Icon className="size-4 text-accent" aria-hidden="true" /> {label}
            </button>
          ))}
        </div>
      )}
    </>
  );
}
