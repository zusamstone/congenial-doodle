import { useEffect, useState, type ReactNode } from 'react';
import { HardDrive, PanelLeft, Pencil, Pin, Search, Settings, SquarePen, Trash2 } from 'lucide-react';
import clsx from 'clsx';
import { NavLink, useLocation, useNavigate } from 'react-router-dom';
import { useApp } from '@/state/app';
import type { Chat } from '@/types';
import { groupByAge } from '@/utils/format';
import { api } from '@/utils/api';
import { ConfirmDialog } from './ConfirmDialog';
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
          isActive && to !== '/' && 'bg-hover',
        )
      }
    >
      {icon}
      {children}
    </NavLink>
  );
}

function ChatItem({ chat, snippet, onDelete }: { chat: Chat; snippet?: string; onDelete: () => void }) {
  const { updateChat } = useApp();
  const [editing, setEditing] = useState(false);
  if (editing) {
    const save = (title: string) => {
      setEditing(false);
      if (title.trim() && title.trim() !== chat.title) {
        updateChat(chat.id, { title: title.trim() }).catch(() => undefined);
      }
    };
    return (
      <input
        autoFocus
        aria-label="Chat name"
        className="field py-1.5"
        defaultValue={chat.title}
        maxLength={255}
        onBlur={(event) => save(event.target.value)}
        onKeyDown={(event) => {
          if (event.key === 'Enter') save(event.currentTarget.value);
          if (event.key === 'Escape') setEditing(false);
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
            'group-focus-within:pr-24 group-hover:pr-24',
            isActive && 'bg-hover',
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
        <button className="btn-icon size-7" aria-label="Delete chat" title="Delete" onClick={onDelete}>
          <Trash2 className="size-3.5" />
        </button>
      </div>
    </div>
  );
}

export function Sidebar({ onClose }: { onClose: () => void }) {
  const { chats, deleteChat } = useApp();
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

  return (
    <aside className="flex w-64 shrink-0 flex-col border-r bg-panel">
      <div className="flex h-12 items-center justify-between pr-2 pl-4">
        <span className="font-semibold">Congenial Doodle</span>
        <button className="btn-icon" onClick={onClose} aria-label="Hide sidebar">
          <PanelLeft className="size-4" />
        </button>
      </div>
      <nav className="space-y-0.5 px-2" aria-label="Main">
        <Item to="/" title="Ctrl+Shift+O" icon={<SquarePen className="size-4" />}>
          New chat
        </Item>
        <Item to="/discover" icon={<Search className="size-4" />}>
          Find models
        </Item>
        <Item to="/library" icon={<HardDrive className="size-4" />}>
          My models
        </Item>
      </nav>
      {chats.length > 0 && (
        <div className="px-3 pt-3">
          <input
            id={SEARCH_ID}
            className="field py-1.5"
            type="search"
            placeholder="Search chats (Ctrl+K)"
            aria-label="Search chats"
            value={query}
            onChange={(event) => setQuery(event.target.value)}
          />
        </div>
      )}
      <div className="min-h-0 flex-1 overflow-y-auto px-2 pb-4">
        {groupByAge(matches).map((group) => (
          <section key={group.label}>
            <h2 className="px-3 pt-4 pb-1 text-xs font-medium text-muted">{group.label}</h2>
            {group.items.map((chat) => (
              <ChatItem key={chat.id} chat={chat} snippet={snippets?.get(chat.id)} onDelete={() => setDeleting(chat)} />
            ))}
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
