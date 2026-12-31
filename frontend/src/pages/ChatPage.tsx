import { Fragment, useEffect, useRef, useState } from 'react';
import { Link, useNavigate, useParams } from 'react-router-dom';
import { ArrowDown, Sparkles } from 'lucide-react';
import { ChangesReview } from '@/components/ChangesReview';
import { Composer } from '@/components/Composer';
import { Markdown } from '@/components/Markdown';
import { ContextUse, SummaryNote } from '@/components/ContextUse';
import { Doodle } from '@/components/Doodle';
import { MessageView, Thinking } from '@/components/MessageView';
import { Steps } from '@/components/Steps';
import { WorkspaceDialog } from '@/components/WorkspaceDialog';
import { useApp } from '@/state/app';
import type { AttachedFile, Message, PictureStage } from '@/types';
import { api, errorText } from '@/utils/api';

const STAGES: Record<PictureStage, string> = {
  describing: 'Writing the description',
  setting_up: 'Setting up the image engine',
  making_room: 'Making room on the graphics card',
  making: 'Making the picture',
};

export function ChatPage() {
  const chatId = Number(useParams().chatId) || null;
  const { chats, messages, summaries, live, unsent, models, engine, modelOf, openChat, createChat, reply, makePicture, retryWith, continueReply, editReply, chooseVersion, copyChat, stop, workspaces, chooseWorkspace } = useApp();
  const [problem, setProblem] = useState<{ chatId: number | null; text: string } | null>(null);
  const [choosing, setChoosing] = useState(false);
  /** Chosen before there is a chat to store it with. */
  const [planned, setPlanned] = useState<string | null>(null);
  const navigate = useNavigate();
  const scroller = useRef<HTMLDivElement>(null);
  const following = useRef(true);
  const [away, setAway] = useState(false);

  const workspace = chatId ? workspaces[chatId]?.path : planned;
  const changes = chatId ? workspaces[chatId]?.waiting : undefined;
  const shown = chatId ? messages[chatId] : undefined;
  const current = live && live.chatId === chatId ? live : null;
  const running = live?.running ?? false;
  const error = current?.error ?? (problem?.chatId === chatId ? problem.text : null);

  useEffect(() => {
    if (!chatId) return;
    following.current = true;
    openChat(chatId).catch((caught) => setProblem({ chatId, text: errorText(caught) }));
  }, [chatId, openChat]);

  // Follow the reply, unless the person scrolled up to read something.
  useEffect(() => {
    if (following.current) scroller.current?.scrollTo({ top: scroller.current.scrollHeight });
  }, [shown, current?.text, current?.thinking, current?.steps, changes, error]);

  useEffect(() => {
    const title = chats.find((chat) => chat.id === chatId)?.title;
    document.title = title ? `${title} - Congenial Doodle` : 'Congenial Doodle';
  }, [chats, chatId]);

  const send = async (text: string, files: AttachedFile[], picture: boolean, style?: string) => {
    following.current = true;
    setProblem(null);
    try {
      const id = chatId ?? (await createChat()).id;
      if (!chatId && planned) await chooseWorkspace(id, planned);
      setPlanned(null);
      if (!chatId) navigate(`/chat/${id}`);
      if (picture) await makePicture(id, text, undefined, undefined, style);
      else await reply(id, text, undefined, files.length ? files : undefined);
    } catch (caught) {
      setProblem({ chatId, text: errorText(caught) });
    }
  };

  const composer = (
    <>
    <Composer
      starters={!chatId && models.length > 0}
      running={running}
      model={modelOf(chatId)}
      unsent={unsent?.chatId === chatId ? unsent : null}
      onSend={(text, files, picture, style) => void send(text, files, picture, style)}
      lastStyle={shown?.findLast((message) => message.extra?.picture)?.extra?.picture?.style}
      onStop={stop}
      workspace={workspace}
      onWorkspace={() => setChoosing(true)}
    />
    {choosing && (
      <WorkspaceDialog
        chatId={chatId}
        path={workspace ?? null}
        onChoose={async (path) => {
          if (chatId) await chooseWorkspace(chatId, path);
          else {
            const found = path && (await api.post<{ path: string }>('/workspaces/allowed', { path }));
            setPlanned(found ? found.path : null);
          }
        }}
        onClose={() => setChoosing(false)}
      />
    )}
    </>
  );

  if (!chatId) {
    return (
      <div className="flex h-full flex-col items-center justify-center px-4 pb-24">
        <Doodle moving className="mb-4 size-24" />
        <h1 className="mb-7 text-center text-3xl font-semibold tracking-tight">
          What's on your mind?
        </h1>
        <div className="w-full max-w-3xl">
          {composer}
          {error && (
            <p role="alert" className="mt-3 text-center text-sm text-bad">
              {error}
            </p>
          )}
          {models.length === 0 && (
            <div className="mt-5 flex flex-wrap items-center justify-center gap-x-4 gap-y-2 text-sm text-muted">
              You need a model first.
              <Link className="btn-primary" to="/discover">
                <Sparkles className="size-4" aria-hidden="true" /> Find one that suits your PC
              </Link>
            </div>
          )}
        </div>
      </div>
    );
  }

  const edit = async (message: Message, text: string): Promise<boolean> => {
    if (message.role === 'user') {
      const answer = shown?.[shown.indexOf(message) + 1];
      return answer?.extra?.made_with
        ? makePicture(chatId, text, message.id, undefined, message.extra?.picture?.style)
        : reply(chatId, text, message.id);
    }
    if (message.extra?.made_with) {
      void makePicture(chatId, undefined, undefined, text);
      return true;
    }
    try {
      await editReply(chatId, message.id, text);
      return true;
    } catch (caught) {
      setProblem({ chatId, text: errorText(caught) });
      return false;
    }
  };
  const branch = async (until: number) => {
    try {
      navigate(`/chat/${(await copyChat(chatId, until)).id}`);
    } catch (caught) {
      setProblem({ chatId, text: errorText(caught) });
    }
  };

  const lastReply = shown?.findLast((message) => message.role === 'assistant');
  const newestSummary = summaries[chatId]?.at(-1);
  const making = current?.picture;
  const waiting = making
    ? STAGES[making.stage] + (making.progress ? ` (${Math.round(making.progress * 100)}%)` : '')
    : typeof current?.shortening === 'number'
      ? `Shortening the chat, so that it keeps fitting the model (${Math.round(current.shortening * 100)}%)`
      : engine?.status === 'installing'
      ? 'Setting up the engine. This happens once.'
      : engine?.status === 'loading'
        ? 'Loading the model'
        : engine?.card && engine.card.kind !== 'chat'
          ? 'Waiting for the graphics card'
          : null;
  return (
    <div className="flex h-full flex-col">
      <div
        ref={scroller}
        className="min-h-0 flex-1 overflow-y-auto"
        onScroll={({ currentTarget: box }) => {
          following.current = box.scrollHeight - box.scrollTop - box.clientHeight < 80;
          setAway(!following.current);
        }}
        onLoadCapture={({ currentTarget: box }) => {
          // A picture only gets its height now.
          if (following.current) box.scrollTo({ top: box.scrollHeight });
        }}
      >
        <div className="mx-auto max-w-3xl space-y-6 px-4 py-6">
          {shown?.map((message) => (
            <Fragment key={message.id}>
              <MessageView
                message={message}
                chatId={chatId}
                busy={running}
                onEdit={(text) => edit(message, text)}
                onVersion={(version) =>
                  void chooseVersion(chatId, message.id, version).catch((caught) =>
                    setProblem({ chatId, text: errorText(caught) }),
                  )
                }
                onBranch={() => void branch(message.id)}
                onRegenerate={
                  message === lastReply
                    ? () => void (message.extra?.made_with ? makePicture(chatId) : reply(chatId))
                    : undefined
                }
                onRetryWith={
                  message === lastReply && models.length > 1 && !message.extra?.made_with
                    ? (model) => void retryWith(chatId, model)
                    : undefined
                }
                onContinue={message === shown.at(-1) && !message.extra?.made_with ? () => void continueReply(chatId) : undefined}
              />
              {newestSummary?.until === message.id && (
                <SummaryNote key={newestSummary.id} chatId={chatId} summary={newestSummary} busy={running} />
              )}
            </Fragment>
          ))}
          {current?.running && (
            <div aria-live="polite" aria-busy="true">
              {current.thinking && <Thinking text={current.thinking} active={!current.text} />}
              {!!current.steps?.length && <Steps steps={current.steps} active={!current.text} />}
              {current.text ? (
                <Markdown>{current.text}</Markdown>
              ) : (
                !current.thinking && !current.steps?.length && (
                  <p className="flex items-center gap-3 text-sm text-muted">
                    <Doodle mood="thinking" moving className="size-9" />
                    {waiting ?? <span className="sr-only">Waiting for the reply</span>}
                  </p>
                )
              )}
            </div>
          )}
          <ChangesReview key={chatId} chatId={chatId} busy={running} />
          {error && (
            <div role="alert" className="rounded-xl border border-bad/40 bg-bad/10 p-4 text-sm">
              <p>{error}</p>
              {shown?.at(-1)?.role === 'user' && (
                <button className="btn-plain mt-3" disabled={running} onClick={() => void (making ? makePicture(chatId) : reply(chatId))}>
                  Try again
                </button>
              )}
            </div>
          )}
        </div>
      </div>
      <div className="relative mx-auto w-full max-w-3xl px-4 pb-4">
        {away && (
          <button
            className="absolute -top-12 left-1/2 flex size-9 -translate-x-1/2 animate-appear items-center justify-center rounded-full border bg-raised shadow-md hover:bg-hover"
            aria-label="Go to the end"
            title="Go to the end"
            onClick={() => scroller.current?.scrollTo({ top: scroller.current.scrollHeight })}
          >
            <ArrowDown className="size-4" />
          </button>
        )}
        {composer}
        <div className="mt-2 flex flex-wrap items-center justify-center gap-x-3 text-xs text-muted">
          <span>Runs on this PC. Models can make mistakes, so check important facts.</span>
          <ContextUse chatId={chatId} busy={running} />
        </div>
      </div>
    </div>
  );
}
