import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from 'react';
import type { AttachedFile, Chat, ChatSummary, Download, EngineState, Hardware, LocalModel, Message, Workspace } from '@/types';
import { ConfirmDialog } from '@/components/ConfirmDialog';
import { rememberModel } from '@/utils/recentModels';
import { ApiError, api, errorText, streamPicture, streamReply, streamShortening } from '@/utils/api';
import { AppContext, type AppState, type LiveReply, type Unsent } from './app';

const LAST_MODEL = 'last-model';
const isActive = (download: Download) =>
  ['queued', 'downloading', 'verifying'].includes(download.status);

export function AppProvider({ children }: { children: ReactNode }) {
  const [chats, setChats] = useState<Chat[]>([]);
  const [models, setModels] = useState<LocalModel[]>([]);
  const [hardware, setHardware] = useState<Hardware | null>(null);
  const [engine, setEngine] = useState<EngineState | null>(null);
  const [downloads, setDownloads] = useState<Download[]>([]);
  const [offline, setOffline] = useState(false);
  const [messages, setMessages] = useState<Record<number, Message[]>>({});
  const [summaries, setSummaries] = useState<Record<number, ChatSummary[]>>({});
  const [workspaces, setWorkspaces] = useState<Record<number, Workspace>>({});
  const [live, setLive] = useState<LiveReply | null>(null);
  const [unsent, setUnsent] = useState<Unsent | null>(null);
  const [warning, setWarning] = useState<{ text: string; answer: (load: boolean) => void } | null>(null);
  const abort = useRef<AbortController | null>(null);
  /** The chat whose messages a reply is changing right now. */
  const writing = useRef<number | null>(null);
  const loadingNow = useRef<{ id: string; done: Promise<void> } | null>(null);
  /** The model the person used last, which new chats get. */
  const [lastModel, setLastModel] = useState(() => localStorage.getItem(LAST_MODEL));
  const engineKind = useRef<string | null>(null);

  const refreshModels = useCallback(
    async () => setModels(await api.get<LocalModel[]>('/models/')),
    [],
  );
  const refreshHardware = useCallback(
    async () => setHardware(await api.get<Hardware>('/system/hardware')),
    [],
  );
  const refreshChats = useCallback(async () => setChats(await api.get<Chat[]>('/chat/')), []);
  const refreshDownloads = useCallback(async () => {
    const next = await api.get<Download[]>('/hub/downloads');
    setDownloads(next);
  }, []);

  // Everything that only needs loading once, retried until the backend answers.
  useEffect(() => {
    let timer: number | undefined;
    let cancelled = false;
    const start = async () => {
      try {
        await Promise.all([refreshChats(), refreshModels(), refreshDownloads()]);
        await refreshHardware();
      } catch {
        if (!cancelled) timer = window.setTimeout(start, 1500);
      }
    };
    void start();
    return () => {
      cancelled = true;
      window.clearTimeout(timer);
    };
  }, [refreshChats, refreshModels, refreshDownloads, refreshHardware]);

  // Follow the engine closely while it is busy, and loosely otherwise.
  const silent = live?.running && !live.text && !live.thinking && !live.picture;
  const busy =
    engine?.status === 'installing' || engine?.status === 'loading' || engine?.card?.kind === 'job' || silent;
  useEffect(() => {
    let cancelled = false;
    const poll = async () => {
      try {
        const state = await api.get<EngineState>('/system/engine');
        if (cancelled) return;
        setEngine(state);
        setOffline(false);
        // An engine that uses the graphics card differently changes which models fit.
        const kind = `${state.backend} ${state.problem}`;
        if (engineKind.current !== null && engineKind.current !== kind) {
          refreshModels().catch(() => undefined);
          refreshHardware().catch(() => undefined);
        }
        engineKind.current = kind;
      } catch {
        if (!cancelled) setOffline(true);
      }
    };
    void poll();
    const timer = window.setInterval(poll, busy ? 700 : 4000);
    return () => {
      cancelled = true;
      window.clearInterval(timer);
    };
  }, [busy, refreshModels, refreshHardware]);

  const downloading = downloads.some(isActive);
  useEffect(() => {
    if (!downloading) return;
    const timer = window.setInterval(() => {
      refreshDownloads().catch(() => undefined);
    }, 1000);
    return () => {
      window.clearInterval(timer);
      // The last download just ended, so its model may be new.
      refreshModels().catch(() => undefined);
    };
  }, [downloading, refreshDownloads, refreshModels]);

  const startLoading = useCallback(async (id: string, context?: number) => {
    setEngine((state) => state && { ...state, status: 'loading', model: id, error: null });
    const load = (force: boolean) =>
      api.post<EngineState>('/models/load', { model: id, context, force });
    try {
      const loaded = await load(false).catch(async (error: unknown) => {
        if (!(error instanceof ApiError && error.status === 409)) throw error;
        // It doesn't seem to fit. The estimate can be wrong, so let the person decide.
        const anyway = await new Promise<boolean>((answer) =>
          setWarning({ text: error.message, answer }),
        );
        setWarning(null);
        if (!anyway) throw error;
        return load(true);
      });
      setEngine(loaded);
      localStorage.setItem(LAST_MODEL, id);
      setLastModel(id);
      rememberModel(id);
    } catch (error) {
      setEngine(await api.get<EngineState>('/system/engine').catch(() => null));
      throw error;
    }
  }, []);

  const loadModel = useCallback(
    async (id: string, context?: number) => {
      const loading = startLoading(id, context);
      loadingNow.current = { id, done: loading };
      try {
        await loading;
      } finally {
        if (loadingNow.current?.done === loading) loadingNow.current = null;
      }
    },
    [startLoading],
  );

  const unloadModel = useCallback(
    async () => setEngine(await api.post<EngineState>('/models/unload')),
    [],
  );

  const installEngine = useCallback<AppState['installEngine']>(async (wanted) => {
    setEngine((state) => state && { ...state, status: 'installing', error: null });
    try {
      setEngine(await api.post<EngineState>('/system/engine/install', { wanted }));
    } catch (error) {
      setEngine(await api.get<EngineState>('/system/engine').catch(() => null));
      throw error;
    }
  }, []);

  const refreshWorkspace = useCallback(async (id: number) => {
    const workspace = await api.get<Workspace>(`/workspaces/${id}`);
    setWorkspaces((all) => ({ ...all, [id]: workspace }));
  }, []);

  const chooseWorkspace = useCallback<AppState['chooseWorkspace']>(
    async (id, path) => {
      const workspace = await api.put<Workspace>(`/workspaces/${id}`, { path });
      setWorkspaces((all) => ({ ...all, [id]: workspace }));
      await refreshChats();
    },
    [refreshChats],
  );

  const decideChange = useCallback<AppState['decideChange']>(
    async (chatId, id, action) => {
      try {
        const workspace = await api.post<Workspace>(
          `/workspaces/${chatId}/changes/${id}/${action}`,
        );
        setWorkspaces((all) => ({ ...all, [chatId]: workspace }));
      } catch (error) {
        // The comparison may be with a newer file now.
        await refreshWorkspace(chatId).catch(() => undefined);
        throw error;
      }
    },
    [refreshWorkspace],
  );

  const openChat = useCallback(async (id: number) => {
    refreshWorkspace(id).catch(() => undefined);
    const [loaded, shortened] = await Promise.all([
      api.get<Message[]>(`/chat/${id}/messages`),
      api.get<ChatSummary[]>(`/chat/${id}/summaries`),
    ]);
    // What was loaded may be older or newer than what the reply has added since.
    if (writing.current === id) return;
    setMessages((all) => ({ ...all, [id]: loaded }));
    setSummaries((all) => ({ ...all, [id]: shortened }));
  }, [refreshWorkspace]);

  const createChat = useCallback(async () => {
    const chat = await api.post<Chat>('/chat/');
    setMessages((all) => ({ ...all, [chat.id]: [] }));
    setChats((all) => [chat, ...all]);
    return chat;
  }, []);

  const updateChat = useCallback<AppState['updateChat']>(
    async (id, changes) => {
      await api.patch<Chat>(`/chat/${id}`, changes);
      await refreshChats();
    },
    [refreshChats],
  );

  const modelOf = useCallback<AppState['modelOf']>(
    (chatId) => {
      const own = chats.find((chat) => chat.id === chatId)?.model;
      // Another app may have loaded something else meanwhile, so the loaded one comes later.
      const known = [own, lastModel].find((id) => id && models.some((model) => model.id === id));
      return known ?? (engine?.status === 'ready' ? engine.model : null) ?? models[0]?.id ?? null;
    },
    [chats, engine, lastModel, models],
  );

  const chooseModel = useCallback<AppState['chooseModel']>(
    async (chatId, id) => {
      const before = chats.find((chat) => chat.id === chatId)?.model;
      const keep = (model: string | null) => {
        setChats((all) => all.map((chat) => (chat.id === chatId ? { ...chat, model } : chat)));
        return api.patch<Chat>(`/chat/${chatId}`, { model });
      };
      // At once, so that a message sent while it loads gets this model.
      if (chatId) await keep(id);
      if (abort.current) {
        // The reply that is being written ends with its own model. The next one loads this.
        setLastModel(id);
        return;
      }
      try {
        await loadModel(id);
      } catch (error) {
        if (chatId) await keep(before ?? null).catch(() => undefined);
        throw error;
      }
    },
    [chats, loadModel],
  );

  const stopOtherUse = useCallback(async () => {
    await api.post('/system/card/stop');
    setEngine(await api.get<EngineState>('/system/engine'));
  }, []);

  const stop = useCallback(() => abort.current?.abort(), []);

  const deleteChat = useCallback(
    async (id: number) => {
      if (live?.chatId === id) stop();
      await api.delete(`/chat/${id}`);
      setChats((all) => all.filter((chat) => chat.id !== id));
    },
    [live?.chatId, stop],
  );

  /** Load what a chat needs, and say which model that is. */
  const ensureModel = useCallback(async (chatId: number | null, wanted?: string) => {
    const own = chats.find((chat) => chat.id === chatId)?.model;
    // A message can be sent while the person's choice is still loading.
    const { current } = loadingNow;
    const model = wanted ?? (current && !own ? current.id : modelOf(chatId));
    if (!model) throw new Error('Download a model first. Open Find models to choose one.');
    if (current?.id === model) await current.done;
    else if (engine?.status !== 'ready' || engine.model !== model) await loadModel(model);
    return model;
  }, [chats, engine, loadModel, modelOf]);

  const addSummary = useCallback(
    (chatId: number, summary: ChatSummary) =>
      setSummaries((all) => ({ ...all, [chatId]: [...(all[chatId] ?? []), summary] })),
    [],
  );

  const updateSummary = useCallback<AppState['updateSummary']>(
    async (chatId, id, text) => {
      const path = `/chat/${chatId}/summaries/${id}`;
      await (text === null ? api.delete(path) : api.put(path, { text }));
      await openChat(chatId);
    },
    [openChat],
  );

  const shorten = useCallback<AppState['shorten']>(
    async (chatId) => {
      if (abort.current) return;
      const controller = new AbortController();
      abort.current = controller;
      const start = { chatId, text: '', thinking: '', error: null, running: true };
      setLive({ ...start, shortening: 0 });
      let error: string | null = null;
      try {
        const model = await ensureModel(chatId);
        for await (const event of streamShortening(chatId, model, controller.signal)) {
          if (event.type === 'shortening') setLive({ ...start, shortening: event.progress });
          else if (event.type === 'shortened') addSummary(chatId, event.summary);
          else if (event.type === 'error') error = event.error;
        }
      } catch (caught) {
        if (!controller.signal.aborted) error = errorText(caught);
      } finally {
        abort.current = null;
        setLive(error ? { ...start, error, running: false } : null);
      }
    },
    [addSummary, ensureModel],
  );

  const copyChat = useCallback<AppState['copyChat']>(
    async (chatId, until) => {
      const chat = await api.post<Chat>(`/chat/${chatId}/copy`, { until });
      await refreshChats();
      return chat;
    },
    [refreshChats],
  );

  const editReply = useCallback<AppState['editReply']>(
    async (chatId, messageId, content) => {
      await api.put(`/chat/${chatId}/messages/${messageId}`, { content });
      await openChat(chatId);
    },
    [openChat],
  );

  const chooseVersion = useCallback<AppState['chooseVersion']>(
    async (chatId, messageId, version) => {
      await api.post(`/chat/${chatId}/messages/${messageId}/version`, { version });
      await openChat(chatId);
    },
    [openChat],
  );

  const write = useCallback(
    async (
      chatId: number, content?: string, replaceFrom?: number, files?: AttachedFile[],
      continuing = false, model?: string, picture = false, description?: string, style?: string,
    ) => {
      if (abort.current) return false;
      const controller = new AbortController();
      abort.current = controller;
      writing.current = chatId;
      const append = (message: Message) =>
        setMessages((all) => ({ ...all, [chatId]: [...(all[chatId] ?? []), message] }));
      setLive({ chatId, text: '', thinking: '', error: null, running: true });
      let error: string | null = null;
      let reload = false;
      let arrived = false;
      const unfinished = continuing ? messages[chatId]?.at(-1) : undefined;
      try {
        const request = {
          // A picture works without a chat model, and doesn't load one just for its description.
          model: picture ? undefined : await ensureModel(chatId, model),
          content,
          continue_reply: continuing,
          replace_from: replaceFrom,
          files: files?.map(({ name, text, picture }) => ({ name, text, picture })),
        };
        const events = picture
          ? streamPicture(chatId, { content, replace_from: replaceFrom, description, style }, controller.signal)
          : streamReply(chatId, request, controller.signal);
        for await (const event of events) {
          if (event.type === 'user') {
            arrived = true;
            setUnsent((message) => (message?.chatId === chatId ? null : message));
            setMessages((all) => {
              let kept = all[chatId] ?? [];
              if (replaceFrom !== undefined) kept = kept.filter((m) => m.id < replaceFrom);
              if (!event.message) {
                while (kept.at(-1)?.role === 'assistant') kept = kept.slice(0, -1);
              }
              return { ...all, [chatId]: event.message ? [...kept, event.message] : kept };
            });
            if (replaceFrom !== undefined) {
              setSummaries((all) => ({
                ...all,
                [chatId]: (all[chatId] ?? []).filter((summary) => summary.until < replaceFrom),
              }));
            }
            if (unfinished) {
              // What there is of the reply moves to the live one, and grows there.
              setLive((state) => state && {
                ...state, text: unfinished.content, thinking: unfinished.thinking_content ?? '',
              });
            }
            refreshChats().catch(() => undefined);
          } else if (event.type === 'shortening') {
            setLive((state) => state && { ...state, shortening: event.progress });
          } else if (event.type === 'shortened') {
            addSummary(chatId, event.summary);
            setLive((state) => state && { ...state, shortening: null });
          } else if (event.type === 'picture') {
            const { stage, progress } = event;
            setLive((state) => state && { ...state, picture: { stage, progress } });
          } else if (event.type === 'step') {
            setLive((state) => state && {
              ...state, shortening: null, steps: [...(state.steps ?? []), event.step],
            });
          } else if (event.type === 'done') {
            if (event.message) append(event.message);
            else reload = true;
          } else if (event.type === 'error') {
            error = event.error;
          } else {
            const key = event.type;
            setLive(
              (state) => state && { ...state, shortening: null, [key]: state[key] + event.text },
            );
          }
        }
      } catch (caught) {
        if (!controller.signal.aborted) error = errorText(caught);
      } finally {
        abort.current = null;
        writing.current = null;
        if (content && replaceFrom === undefined && !arrived) {
          setUnsent({ chatId, text: content, files: files ?? [], picture });
        }
        await refreshWorkspace(chatId).catch(() => undefined);
        if (reload) await openChat(chatId).catch(() => undefined);
        if (controller.signal.aborted || error) {
          // The backend keeps what was written. Give it a moment to save that.
          await new Promise((resolve) => setTimeout(resolve, 250));
          await openChat(chatId).catch(() => undefined);
        }
        setLive(error ? { chatId, text: '', thinking: '', error, running: false, picture: picture ? { stage: 'making', progress: null } : undefined } : null);
      }
      return arrived;
    },
    [addSummary, ensureModel, messages, openChat, refreshChats, refreshWorkspace],
  );
  const reply = useCallback<AppState['reply']>(
    (chatId, content, replaceFrom, files) => write(chatId, content, replaceFrom, files),
    [write],
  );
  const makePicture = useCallback<AppState['makePicture']>(
    (chatId, content, replaceFrom, description, style) =>
      write(chatId, content, replaceFrom, undefined, false, undefined, true, description, style),
    [write],
  );
  const retryWith = useCallback<AppState['retryWith']>(
    async (chatId, model) => {
      await write(chatId, undefined, undefined, undefined, false, model);
    },
    [write],
  );
  const continueReply = useCallback<AppState['continueReply']>(
    async (chatId) => {
      await write(chatId, undefined, undefined, undefined, true);
    },
    [write],
  );

  const value = useMemo<AppState>(
    () => ({
      chats, models, hardware, engine, downloads, offline, messages, summaries, workspaces, live, unsent,
      refreshChats, refreshModels, refreshHardware, refreshDownloads, loadModel, unloadModel, installEngine,
      modelOf, chooseModel, stopOtherUse,
      openChat, createChat, updateChat, deleteChat, reply, makePicture, retryWith, continueReply,
      editReply, chooseVersion, copyChat, shorten, updateSummary,
      chooseWorkspace, decideChange, ensureModel, stop,
    }),
    [
      chats, models, hardware, engine, downloads, offline, messages, summaries, workspaces, live, unsent,
      refreshChats, refreshModels, refreshHardware, refreshDownloads, loadModel, unloadModel, installEngine,
      modelOf, chooseModel, stopOtherUse,
      openChat, createChat, updateChat, deleteChat, reply, makePicture, retryWith, continueReply,
      editReply, chooseVersion, copyChat, shorten, updateSummary,
      chooseWorkspace, decideChange, ensureModel, stop,
    ],
  );
  return (
    <AppContext.Provider value={value}>
      {children}
      {warning && (
        <ConfirmDialog
          title="Load this model?"
          message={warning.text}
          confirm="Load anyway"
          onConfirm={() => warning.answer(true)}
          onCancel={() => warning.answer(false)}
        />
      )}
    </AppContext.Provider>
  );
}
