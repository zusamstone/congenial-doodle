import { useEffect, useState, type ReactNode } from 'react';
import {
  FolderClosed, FolderInput, FolderMinus, FolderOpen, Library, PackageSearch, PanelLeft, Pencil, Pin,
  Search, Server, Settings, SquarePen, Trash2,
} from 'lucide-react';
import clsx from 'clsx';
import { NavLink, useLocation, useNavigate } from 'react-router-dom';
import { useApp } from '@/state/app';
import type { Chat, Folder } from '@/types';
import { groupByAge } from '@/utils/format';
import { api } from '@/utils/api';
import { ConfirmDialog } from './ConfirmDialog';
import { Doodle } from './Doodle';
import { MoveDialog } from './MoveDialog';
import { SEARCH_ID } from './searchId';

function Item({ to, icon, title, children }: {
  to: string;
  icon: ReactNode;
  title?: string;
  children: ReactNode;
}) {
  return (
    <NavLink
      to={to}
      title={title}
      end
      className={({ isActive }) =>
        clsx(
          'flex items-center gap-3 rounded-lg px-3 py-2 text-sm hover:bg-hover',
          isActive && to !== '/' && 'bg-hover font-medium',
        )
      }
    >
      {icon}
      {children}
    </NavLink>
  );
}

/** A name being changed in place. Enter or clicking elsewhere keeps it, Escape doesn't. */
function NameField({ label, name, onDone }: {
  label: string;
  name: string;
  onDone: (name: string | null) => void;
}) {
  const save = (value: string) => {
    const wanted = value.trim();
    onDone(wanted && wanted !== name ? wanted : null);
  };
  return (
    <input
      autoFocus
      aria-label={label}
      className="field py-1.5"
      defaultValue={name}
      maxLength={255}
      onBlur={(event) => save(event.target.value)}
      onKeyDown={(event) => {
        if (event.key === 'Enter') save(event.currentTarget.value);
        if (event.key === 'Escape') {
          event.preventDefault();
          onDone(null);
        }
      }}
    />
  );
}

function FolderItem({ folder, count, onChanged, children }: {
  folder: Folder;
  count: number;
  onChanged: () => Promise<void>;
  children: ReactNode;
}) {
  const key = `folder-${folder.id}`;
  const [open, setOpen] = useState(() => localStorage.getItem(key) !== 'closed');
  const [editing, setEditing] = useState(false);
  const change = (request: Promise<unknown>) => {
    request.then(onChanged).catch(() => undefined);
  };
  if (editing) {
    return (
      <NameField
        label="Folder name"
        name={folder.name}
        onDone={(name) => {
          setEditing(false);
          if (name) change(api.put(`/folders/${folder.id}`, { name }));
        }}
      />
    );
  }
  return (
    <section aria-label={folder.name}>
      <div className="group relative">
        <button
          className="flex w-full items-center gap-2 rounded-lg px-3 py-1.5 text-left text-sm hover:bg-hover"
          aria-expanded={open}
          onClick={() => {
            localStorage.setItem(key, open ? 'closed' : 'open');
            setOpen(!open);
          }}
        >
          {open ? <FolderOpen className="size-4 shrink-0" /> : <FolderClosed className="size-4 shrink-0" />}
          <span className="truncate font-medium">{folder.name}</span>
          <span className="text-xs text-muted group-focus-within:invisible group-hover:invisible">{count}</span>
        </button>
        <div className="absolute inset-y-0 right-1 flex items-center bg-hover opacity-0 group-focus-within:opacity-100 group-hover:opacity-100">
          <button
            className="btn-icon size-7"
            aria-label={`Rename folder ${folder.name}`}
            title="Rename"
            onClick={() => setEditing(true)}
          >
            <Pencil className="size-3.5" />
          </button>
          <button
            className="btn-icon size-7"
            aria-label={`Remove folder ${folder.name}`}
            title="Remove the folder and keep its chats"
            onClick={() => change(api.delete(`/folders/${folder.id}`))}
          >
            <FolderMinus className="size-3.5" />
          </button>
        </div>
      </div>
      {open && <div className="ml-3 border-l pl-1">{children}</div>}
    </section>
  );
}

function ChatItem({ chat, snippet, onDelete, onMove }: {
  chat: Chat;
  snippet?: string;
  onDelete: () => void;
  onMove: () => void;
}) {
  const { updateChat } = useApp();
  const [editing, setEditing] = useState(false);
  if (editing) {
    return (
      <NameField
        label="Chat name"
        name={chat.title}
        onDone={(title) => {
          setEditing(false);
          if (title) updateChat(chat.id, { title }).catch(() => undefined);
        }}
      />
    );
  }
  return (
    <div className="group relative">
      <NavLink
        to={`/chat/${chat.id}`}
        className={({ isActive }) =>
          clsx(
            'block truncate rounded-lg px-3 py-1.5 text-sm hover:bg-hover',
            'group-focus-within:pr-31 group-hover:pr-31',
            isActive && 'bg-hover font-medium',
          )
        }
      >
        {chat.title}
        {snippet && <span className="block truncate text-xs text-muted">{snippet}</span>}
      </NavLink>
      <div className="absolute inset-y-0 right-1 flex items-center opacity-0 group-focus-within:opacity-100 group-hover:opacity-100">
        <button
          className="btn-icon size-7"
          aria-label={chat.pinned ? 'Unpin chat' : 'Pin chat'}
          title={chat.pinned ? 'Unpin' : 'Pin'}
          onClick={() => updateChat(chat.id, { pinned: !chat.pinned }).catch(() => undefined)}
        >
          <Pin className={clsx('size-3.5', chat.pinned && 'fill-current')} />
        </button>
        <button
          className="btn-icon size-7"
          aria-label="Rename chat"
          title="Rename"
          onClick={() => setEditing(true)}
        >
          <Pencil className="size-3.5" />
        </button>
        <button
          className="btn-icon size-7"
          aria-label="Move to a folder"
          title="Move to a folder"
          onClick={onMove}
        >
          <FolderInput className="size-3.5" />
        </button>
        <button className="btn-icon size-7" aria-label="Delete chat" title="Delete" onClick={onDelete}>
          <Trash2 className="size-3.5" />
        </button>
      </div>
    </div>
  );
}

export function Sidebar({ onClose }: { onClose: () => void }) {
  const { chats, deleteChat, refreshChats } = useApp();
  const [folders, setFolders] = useState<Folder[]>([]);
  const [moving, setMoving] = useState<Chat | null>(null);
  const [query, setQuery] = useState('');
  const [deleting, setDeleting] = useState<Chat | null>(null);
  const navigate = useNavigate();
  const { pathname } = useLocation();
  const [found, setFound] = useState<{ query: string; snippets: Map<number, string> } | null>(null);
  const wanted = query.trim();
  const snippets = found?.query === wanted ? found.snippets : undefined;
  const matches = chats.filter(
    (chat) => chat.title.toLowerCase().includes(wanted.toLowerCase()) || snippets?.has(chat.id),
  );

  const inFolders = chats.map((chat) => chat.folder_id).join();
  useEffect(() => {
    // Also after a chat has moved, since that can make a new folder.
    api.get<Folder[]>('/folders/').then(setFolders).catch(() => undefined);
  }, [inFolders]);

  // Titles match at once. What was written in the chats takes a moment.
  useEffect(() => {
    if (wanted.length < 2) return;
    const controller = new AbortController();
    const timer = setTimeout(() => {
      api
        .get<{ chat_id: number; snippet: string }[]>(
          `/chat/search?${new URLSearchParams({ q: wanted })}`,
          controller.signal,
        )
        .then((results) =>
          setFound({ query: wanted, snippets: new Map(results.map((r) => [r.chat_id, r.snippet])) }),
        )
        .catch(() => undefined);
    }, 200);
    return () => {
      clearTimeout(timer);
      controller.abort();
    };
  }, [wanted]);

  const confirmDelete = async () => {
    if (!deleting) return;
    setDeleting(null);
    await deleteChat(deleting.id).catch(() => undefined);
    if (pathname === `/chat/${deleting.id}`) navigate('/');
  };

  const item = (chat: Chat) => (
    <ChatItem
      key={chat.id}
      chat={chat}
      snippet={snippets?.get(chat.id)}
      onDelete={() => setDeleting(chat)}
      onMove={() => setMoving(chat)}
    />
  );
  // Searching looks everywhere, so its results are one list.
  const known = new Set(wanted ? [] : folders.map((folder) => folder.id));
  const loose = matches.filter((chat) => chat.folder_id === null || !known.has(chat.folder_id));

  return (
    <aside className="flex w-64 shrink-0 flex-col border-r bg-panel max-md:absolute max-md:inset-y-0 max-md:left-0 max-md:z-30 max-md:shadow-xl">
      <div className="flex h-12 items-center justify-between pr-2 pl-3">
        <span className="flex items-center gap-2 font-semibold">
          <Doodle className="size-7" />
          Congenial Doodle
        </span>
        <button className="btn-icon" onClick={onClose} aria-label="Hide sidebar">
          <PanelLeft className="size-4" />
        </button>
      </div>
      <nav className="space-y-0.5 px-2" aria-label="Main">
        <Item to="/" title="Ctrl+Shift+O" icon={<SquarePen className="size-4" />}>
          New chat
        </Item>
        <Item to="/discover" icon={<PackageSearch className="size-4" />}>
          Find models
        </Item>
        <Item to="/library" icon={<Library className="size-4" />}>
          My models
        </Item>
        <Item to="/server" icon={<Server className="size-4" />}>
          Local server
        </Item>
      </nav>
      {chats.length > 0 && (
        <div className="relative px-3 pt-3">
          <Search className="pointer-events-none absolute top-[calc(50%+0.375rem)] left-5.5 size-3.5 -translate-y-1/2 text-muted" />
          <input
            id={SEARCH_ID}
            className="field py-1.5 pl-8"
            type="search"
            placeholder="Search chats (Ctrl+K)"
            aria-label="Search chats"
            value={query}
            onChange={(event) => setQuery(event.target.value)}
          />
        </div>
      )}
      <div className="min-h-0 flex-1 overflow-y-auto px-2 pb-4">
        {!wanted && folders.length > 0 && (
          <div className="pt-3">
            {folders.map((folder) => {
              const inside = chats.filter((chat) => chat.folder_id === folder.id);
              return (
                <FolderItem
                  key={folder.id}
                  folder={folder}
                  count={inside.length}
                  onChanged={async () => {
                    setFolders(await api.get<Folder[]>('/folders/'));
                    await refreshChats();
                  }}
                >
                  {inside.map(item)}
                </FolderItem>
              );
            })}
          </div>
        )}
        {groupByAge(loose).map((group) => (
          <section key={group.label}>
            <h2 className="px-3 pt-4 pb-1 text-xs font-medium text-muted">{group.label}</h2>
            {group.items.map(item)}
          </section>
        ))}
        {wanted && matches.length === 0 && (
          <p className="px-3 pt-4 text-sm text-muted">No chats match.</p>
        )}
      </div>
      <div className="border-t p-2">
        <Item to="/settings" icon={<Settings className="size-4" />}>
          Settings
        </Item>
      </div>
      {moving && <MoveDialog chat={moving} folders={folders} onClose={() => setMoving(null)} />}
      {deleting && (
        <ConfirmDialog
          title="Delete chat?"
          message={`"${deleting.title}" will be deleted for good.`}
          confirm="Delete"
          onConfirm={() => void confirmDelete()}
          onCancel={() => setDeleting(null)}
        />
      )}
    </aside>
  );
}
