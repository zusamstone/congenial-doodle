import { useEffect, useRef, useState } from 'react';
import { useApp } from '@/state/app';
import type { Chat, Folder } from '@/types';
import { api, errorText } from '@/utils/api';

/** Choose the folder of a chat, or make a new one for it. */
export function MoveDialog({ chat, folders, onClose }: {
  chat: Chat;
  folders: Folder[];
  onClose: () => void;
}) {
  const { updateChat } = useApp();
  const [place, setPlace] = useState(folders.length ? String(chat.folder_id ?? '') : 'new');
  const [name, setName] = useState('');
  const [error, setError] = useState<string | null>(null);
  const dialog = useRef<HTMLDialogElement>(null);
  useEffect(() => dialog.current?.showModal(), []);

  const move = async () => {
    try {
      const folder =
        place === 'new' ? (await api.post<Folder>('/folders/', { name })).id : Number(place) || null;
      await updateChat(chat.id, { folder_id: folder });
      onClose();
    } catch (caught) {
      setError(errorText(caught));
    }
  };
  return (
    <dialog
      ref={dialog}
      onCancel={onClose}
      aria-labelledby="move-title"
      className="m-auto w-full max-w-sm rounded-2xl border bg-raised p-5 text-text shadow-xl backdrop:bg-black/50"
    >
      <form
        onSubmit={(event) => {
          event.preventDefault();
          void move();
        }}
      >
        <h2 id="move-title" className="font-semibold">
          Move to a folder
        </h2>
        <p className="mt-1 truncate text-sm text-muted">{chat.title}</p>
        <select
          className="field mt-3"
          aria-label="Folder"
          value={place}
          onChange={(event) => setPlace(event.target.value)}
        >
          <option value="">No folder</option>
          {folders.map((folder) => (
            <option key={folder.id} value={folder.id}>
              {folder.name}
            </option>
          ))}
          <option value="new">New folder</option>
        </select>
        {place === 'new' && (
          <input
            autoFocus
            className="field mt-2"
            aria-label="Name of the new folder"
            placeholder="Name of the new folder"
            maxLength={255}
            value={name}
            onChange={(event) => setName(event.target.value)}
          />
        )}
        {error && (
          <p role="alert" className="mt-2 text-sm text-bad">
            {error}
          </p>
        )}
        <div className="mt-4 flex justify-end gap-2">
          <button type="button" className="btn-plain" onClick={onClose}>
            Cancel
          </button>
          <button className="btn-primary" disabled={place === 'new' && !name.trim()}>
            Move
          </button>
        </div>
      </form>
    </dialog>
  );
}
