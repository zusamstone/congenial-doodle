import { useEffect, useRef, useState } from 'react';
import { Download, GitBranch, ScrollText } from 'lucide-react';
import clsx from 'clsx';
import { useMatch, useNavigate } from 'react-router-dom';
import { useApp } from '@/state/app';
import type { Chat } from '@/types';
import { api, errorText } from '@/utils/api';

interface SavedInstructions {
  id: number;
  name: string;
  prompt: string;
}

/** Choose saved instructions, save these for other chats, or delete saved ones. */
function Saved({ text, onChoose, onError }: {
  text: string;
  onChoose: (text: string) => void;
  onError: (error: unknown) => void;
}) {
  const [all, setAll] = useState<SavedInstructions[]>([]);
  const [name, setName] = useState<string | null>(null);
  const refresh = () => api.get<SavedInstructions[]>('/system-prompts/').then(setAll);
  useEffect(() => {
    refresh().catch(() => undefined);
  }, []);
  const chosen = all.find((one) => one.prompt === text.trim());

  const save = async () => {
    try {
      await api.post('/system-prompts/', { name: name?.trim(), prompt: text.trim() });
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
            if (one) onChoose(one.prompt);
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

function Instructions({ chat, onClose }: { chat?: Chat; onClose: () => void }) {
  const { createChat, updateChat } = useApp();
  const [text, setText] = useState(chat?.system_prompt ?? '');
  const [error, setError] = useState<string | null>(null);
  const dialog = useRef<HTMLDialogElement>(null);
  const navigate = useNavigate();
  useEffect(() => dialog.current?.showModal(), []);

  const save = async () => {
    try {
      if (chat || text.trim()) {
        const { id } = chat ?? (await createChat());
        await updateChat(id, { system_prompt: text.trim() || null });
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
      <Saved text={text} onChoose={setText} onError={(caught) => setError(errorText(caught))} />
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
