import { useEffect, useRef, useState } from 'react';
import { Download, ScrollText } from 'lucide-react';
import clsx from 'clsx';
import { useMatch } from 'react-router-dom';
import { useApp } from '@/state/app';
import type { Chat } from '@/types';
import { errorText } from '@/utils/api';

function Instructions({ chat, onClose }: { chat: Chat; onClose: () => void }) {
  const { updateChat } = useApp();
  const [text, setText] = useState(chat.system_prompt ?? '');
  const [error, setError] = useState<string | null>(null);
  const dialog = useRef<HTMLDialogElement>(null);
  useEffect(() => dialog.current?.showModal(), []);

  const save = async () => {
    try {
      await updateChat(chat.id, { system_prompt: text.trim() || null });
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
  const { chats } = useApp();
  const id = Number(useMatch('/chat/:chatId')?.params.chatId);
  const chat = chats.find((one) => one.id === id);
  const [editing, setEditing] = useState(false);
  if (!chat) return null;
  return (
    <div className="ml-auto flex">
      <button
        className={clsx('btn-icon', chat.system_prompt && 'text-accent')}
        aria-label="Instructions for this chat"
        title="Instructions for this chat"
        onClick={() => setEditing(true)}
      >
        <ScrollText className="size-4" />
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
      {editing && <Instructions key={chat.id} chat={chat} onClose={() => setEditing(false)} />}
    </div>
  );
}
