import { useEffect, useState } from 'react';
import { Download, GitBranch, ScrollText } from 'lucide-react';
import clsx from 'clsx';
import { useMatch, useNavigate } from 'react-router-dom';
import { useApp } from '@/state/app';
import type { Chat, ModelSettingsInfo, ReplyStyle } from '@/types';
import { api, errorText } from '@/utils/api';
import { modelName } from '@/utils/format';
import { useDialog } from './useDialog';

interface SavedInstructions {
  id: number;
  name: string;
  prompt: string;
  default_settings: ReplyStyle | null;
}

const USUAL: ReplyStyle = { temperature: null, thinking: null, max_tokens: null };
const sameStyle = (a: ReplyStyle, b: ReplyStyle) =>
  a.temperature === b.temperature && a.thinking === b.thinking && a.max_tokens === b.max_tokens;

/** Choose saved instructions, save these for other chats, or delete saved ones. */
function Saved({ text, style, onChoose, onError }: {
  text: string;
  style: ReplyStyle;
  onChoose: (text: string, style: ReplyStyle) => void;
  onError: (error: unknown) => void;
}) {
  const [all, setAll] = useState<SavedInstructions[]>([]);
  const [name, setName] = useState<string | null>(null);
  const refresh = () => api.get<SavedInstructions[]>('/system-prompts/').then(setAll);
  useEffect(() => {
    refresh().catch(() => undefined);
  }, []);
  const chosen = all.find(
    (one) => one.prompt === text.trim() && sameStyle(one.default_settings ?? USUAL, style),
  );

  const save = async () => {
    try {
      await api.post('/system-prompts/', {
        name: name?.trim(), prompt: text.trim(), default_settings: style,
      });
      setName(null);
      await refresh();
    } catch (caught) {
      onError(caught);
    }
  };
  const remove = async (id: number) => {
    try {
      await api.delete(`/system-prompts/${id}`);
      await refresh();
    } catch (caught) {
      onError(caught);
    }
  };

  if (name !== null) {
    return (
      <form
        className="mt-3 flex gap-2"
        onSubmit={(event) => {
          event.preventDefault();
          void save();
        }}
      >
        <input
          autoFocus
          className="field"
          aria-label="Name for these instructions"
          placeholder="Name, such as Spanish tutor"
          maxLength={255}
          value={name}
          onChange={(event) => setName(event.target.value)}
        />
        <button type="button" className="btn-plain" onClick={() => setName(null)}>
          Back
        </button>
        <button className="btn-primary" disabled={!name.trim()}>
          Keep
        </button>
      </form>
    );
  }
  return (
    <div className="mt-3 flex flex-wrap items-center gap-2">
      {all.length > 0 && (
        <select
          className="field w-auto min-w-0 flex-1"
          aria-label="Saved instructions"
          value={chosen?.id ?? ''}
          onChange={(event) => {
            const one = all.find((each) => each.id === Number(event.target.value));
            if (one) onChoose(one.prompt, one.default_settings ?? USUAL);
          }}
        >
          <option value="" disabled>
            Use saved instructions
          </option>
          {all.map((one) => (
            <option key={one.id} value={one.id}>
              {one.name}
            </option>
          ))}
        </select>
      )}
      {chosen ? (
        <button className="btn-plain" onClick={() => void remove(chosen.id)}>
          Delete "{chosen.name}"
        </button>
      ) : (
        text.trim() && (
          <button className="btn-plain" onClick={() => setName('')}>
            Keep for other chats
          </button>
        )
      )}
    </div>
  );
}

/** How replies are written in one chat. `model` is the loaded one, which the creativity is for. */
function Style({ style, model, own, change }: {
  style: ReplyStyle;
  model: string | null;
  /** The creativity that the model uses when this chat chooses none. */
  own: number;
  change: (style: ReplyStyle) => void;
}) {
  const field = (title: string, value: string, choices: [string, string][], set: (value: string) => void) => (
    <label className="block min-w-0 flex-1 space-y-1 text-sm">
      <span className="block font-medium">{title}</span>
      <select className="field" value={value} onChange={(event) => set(event.target.value)}>
        {/* A value from elsewhere still shows as what it is. */}
        {(choices.some(([choice]) => choice === value) ? choices : [...choices, [value, value]]).map(
          ([choice, name]) => (
            <option key={choice} value={choice}>
              {name}
            </option>
          ),
        )}
      </select>
    </label>
  );
  const number = (value: string) => (value ? Number(value) : null);
  return (
    <div className="mt-3 flex flex-wrap gap-3">
      <div className="w-full space-y-1 text-sm">
        <div className="flex items-baseline justify-between gap-3">
          <span className="font-medium">Creativity</span>
          <span className="text-muted">
            {style.temperature === null ? `${own}, the model's own` : `${style.temperature}, for this chat`}
          </span>
        </div>
        <input
          type="range"
          className="w-full accent-accent"
          aria-label="Creativity"
          min={0}
          max={1.5}
          step={0.1}
          value={style.temperature ?? own}
          onChange={(event) => change({ ...style, temperature: Number(event.target.value) })}
        />
        {style.temperature !== null && (
          <button
            type="button"
            className="text-xs text-accent hover:underline"
            onClick={() => change({ ...style, temperature: null })}
          >
            Use the model's own ({own})
          </button>
        )}
      </div>
      {field('Thinking', style.thinking ?? '', [
        ['', 'As usual'], ['off', 'Off'], ['brief', 'Brief'], ['long', 'Longer'],
      ], (value) => change({ ...style, thinking: (value || null) as ReplyStyle['thinking'] }))}
      {field('Longest reply', `${style.max_tokens ?? ''}`, [
        ['', 'As usual'], ['300', 'A paragraph or two'], ['1000', 'About a page'], ['4000', 'Several pages'],
      ], (value) => change({ ...style, max_tokens: number(value) }))}
      <p className="w-full text-xs text-muted">
        A reply stops at its longest length, also in the middle of a sentence. Thinking counts too.
        {model &&
          ` Creativity is remembered for this chat and for ${modelName(model)}. Another model in this chat keeps its own.`}
      </p>
    </div>
  );
}

function Instructions({ chat, onClose }: { chat?: Chat; onClose: () => void }) {
  const { createChat, updateChat, engine } = useApp();
  // The creativity that suits one model is wrong for the next, so it is kept for each.
  const [model] = useState(engine?.status === 'ready' ? engine.model : null);
  const forModel = model ? `?${new URLSearchParams({ model }).toString()}` : '';
  const [text, setText] = useState(chat?.system_prompt ?? '');
  // Null until it is known, so that saving early doesn't erase it.
  const [style, setStyle] = useState<ReplyStyle | null>(chat ? null : USUAL);
  const [error, setError] = useState<string | null>(null);
  const id = chat?.id;
  useEffect(() => {
    if (id === undefined) return;
    api
      .get<ReplyStyle>(`/chat/${id}/style${forModel}`)
      .then(setStyle)
      .catch((caught) => setError(errorText(caught)));
  }, [id, forModel]);
  // Where the slider stands until this chat gets a creativity of its own.
  const [own, setOwn] = useState(0.7);
  useEffect(() => {
    if (!forModel) return;
    api
      .get<ModelSettingsInfo>(`/models/settings${forModel}`)
      .then((found) => setOwn(found.chosen?.temperature ?? found.defaults.temperature))
      .catch(() => undefined);
  }, [forModel]);
  const dialog = useDialog();
  const navigate = useNavigate();

  const save = async () => {
    try {
      if (chat || text.trim() || (style && !sameStyle(style, USUAL))) {
        const { id } = chat ?? (await createChat());
        await updateChat(id, { system_prompt: text.trim() || null });
        if (style) await api.put(`/chat/${id}/style${forModel}`, style);
        if (!chat) navigate(`/chat/${id}`);
      }
      onClose();
    } catch (caught) {
      setError(errorText(caught));
    }
  };
  return (
    <dialog
      ref={dialog}
      onCancel={onClose}
      aria-labelledby="instructions-title"
      className="m-auto w-full max-w-lg rounded-2xl border bg-raised p-5 text-text shadow-xl backdrop:bg-black/50"
    >
      <h2 id="instructions-title" className="font-semibold">
        Instructions for this chat
      </h2>
      <p className="mt-1 text-sm text-muted">
        The model follows these in this chat, in place of the ones in Settings. Leave it empty to
        use those.
      </p>
      <textarea
        autoFocus
        aria-label="Instructions for this chat"
        placeholder="For example: You are my Spanish tutor. Correct my mistakes."
        className="field mt-3 min-h-36"
        maxLength={50000}
        value={text}
        onChange={(event) => setText(event.target.value)}
      />
      {style && <Style style={style} model={model} own={own} change={setStyle} />}
      <Saved
        text={text}
        style={style ?? USUAL}
        onChoose={(prompt, chosen) => {
          setText(prompt);
          setStyle(chosen);
        }}
        onError={(caught) => setError(errorText(caught))}
      />
      {error && (
        <p role="alert" className="mt-2 text-sm text-bad">
          {error}
        </p>
      )}
      <div className="mt-4 flex justify-end gap-2">
        <button className="btn-plain" onClick={onClose}>
          Cancel
        </button>
        <button className="btn-primary" onClick={() => void save()}>
          Save
        </button>
      </div>
    </dialog>
  );
}

/** What can be done with the open chat, at the top right. */
export function ChatActions() {
  const { chats, copyChat } = useApp();
  const id = Number(useMatch('/chat/:chatId')?.params.chatId);
  const isNew = useMatch('/') !== null;
  const chat = chats.find((one) => one.id === id);
  const [editing, setEditing] = useState(false);
  const navigate = useNavigate();
  if (!chat && !isNew) return null;
  return (
    <div className="ml-auto flex">
      <button
        className={clsx('btn-icon', chat?.system_prompt && 'text-accent')}
        aria-label="Instructions for this chat"
        title="Instructions for this chat"
        onClick={() => setEditing(true)}
      >
        <ScrollText className="size-4" />
      </button>
      {chat && (
        <>
          <button
            className="btn-icon"
            aria-label="Copy this chat"
            title="Copy this chat"
            onClick={() => {
              copyChat(chat.id)
                .then((copy) => navigate(`/chat/${copy.id}`))
                .catch(() => undefined);
            }}
          >
            <GitBranch className="size-4" />
          </button>
          <a
            className="btn-icon"
            href={`/api/chat/${chat.id}/export`}
            download
            aria-label="Save chat to a file"
            title="Save chat to a file"
          >
            <Download className="size-4" />
          </a>
        </>
      )}
      {editing && <Instructions key={chat?.id} chat={chat} onClose={() => setEditing(false)} />}
    </div>
  );
}
