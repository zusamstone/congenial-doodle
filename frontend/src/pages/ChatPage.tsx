import { Fragment, useEffect, useRef, useState } from 'react';
import { Link, useNavigate, useParams } from 'react-router-dom';
import { Composer } from '@/components/Composer';
import { Markdown } from '@/components/Markdown';
import { ContextUse, SummaryNote } from '@/components/ContextUse';
import { MessageView, Thinking } from '@/components/MessageView';
import { useApp } from '@/state/app';
import type { AttachedFile, Message } from '@/types';
import { errorText } from '@/utils/api';

export function ChatPage() {
  const chatId = Number(useParams().chatId) || null;
  const { chats, messages, summaries, live, unsent, models, engine, openChat, createChat, reply, continueReply, editReply, chooseVersion, copyChat, stop } = useApp();
  const [problem, setProblem] = useState<{ chatId: number | null; text: string } | null>(null);
  const navigate = useNavigate();
  const scroller = useRef<HTMLDivElement>(null);
  const following = useRef(true);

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
  }, [shown, current?.text, current?.thinking, error]);

  useEffect(() => {
    const title = chats.find((chat) => chat.id === chatId)?.title;
    document.title = title ? `${title} - Congenial Doodle` : 'Congenial Doodle';
  }, [chats, chatId]);

  const send = async (text: string, files: AttachedFile[]) => {
    following.current = true;
    setProblem(null);
    try {
      const id = chatId ?? (await createChat()).id;
      if (!chatId) navigate(`/chat/${id}`);
      await reply(id, text, undefined, files.length ? files : undefined);
    } catch (caught) {
      setProblem({ chatId, text: errorText(caught) });
    }
  };

  const composer = (
    <Composer
      running={running}
      unsent={unsent?.chatId === chatId ? unsent : null}
      onSend={(text, files) => void send(text, files)}
      onStop={stop}
    />
  );

  if (!chatId) {
    return (
      <div className="flex h-full flex-col items-center justify-center px-4 pb-24">
        <h1 className="mb-8 text-center text-3xl font-semibold tracking-tight">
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
            <p className="mt-4 text-center text-sm text-muted">
              You need a model first.{' '}
              <Link className="text-accent underline" to="/discover">
                Find one that suits your PC
              </Link>
            </p>
          )}
        </div>
      </div>
    );
  }

  const edit = async (message: Message, text: string) => {
    if (message.role === 'user') return reply(chatId, text, message.id);
    await editReply(chatId, message.id, text).catch((caught) =>
      setProblem({ chatId, text: errorText(caught) }),
    );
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
  const waiting =
    typeof current?.shortening === 'number'
      ? `Shortening the chat, so that it keeps fitting the model (${Math.round(current.shortening * 100)}%)`
      : engine?.status === 'installing'
      ? 'Setting up the engine. This happens once.'
      : engine?.status === 'loading'
        ? 'Loading the model'
        : null;
  return (
    <div className="flex h-full flex-col">
      <div
        ref={scroller}
        className="min-h-0 flex-1 overflow-y-auto"
        onScroll={({ currentTarget: box }) => {
          following.current = box.scrollHeight - box.scrollTop - box.clientHeight < 80;
        }}
      >
        <div className="mx-auto max-w-3xl space-y-6 px-4 py-6">
          {shown?.map((message) => (
            <Fragment key={message.id}>
              <MessageView
                message={message}
                chatId={chatId}
                busy={running}
                onEdit={(text) => void edit(message, text)}
                onVersion={(version) =>
                  void chooseVersion(chatId, message.id, version).catch((caught) =>
                    setProblem({ chatId, text: errorText(caught) }),
                  )
                }
                onBranch={() => void branch(message.id)}
                onRegenerate={message === lastReply ? () => void reply(chatId) : undefined}
                onContinue={message === shown.at(-1) ? () => void continueReply(chatId) : undefined}
              />
              {newestSummary?.until === message.id && (
                <SummaryNote key={newestSummary.id} chatId={chatId} summary={newestSummary} busy={running} />
              )}
            </Fragment>
          ))}
          {current?.running && (
            <div aria-live="polite" aria-busy="true">
              {current.thinking && <Thinking text={current.thinking} active={!current.text} />}
              {current.text ? (
                <Markdown>{current.text}</Markdown>
              ) : (
                !current.thinking && (
                  <p className="flex items-center gap-3 text-sm text-muted">
                    <span className="size-3 animate-pulse rounded-full bg-accent" />
                    {waiting}
                  </p>
                )
              )}
            </div>
          )}
          {error && (
            <div role="alert" className="rounded-xl border border-bad/40 bg-bad/10 p-4 text-sm">
              <p>{error}</p>
              {shown?.at(-1)?.role === 'user' && (
                <button className="btn-plain mt-3" disabled={running} onClick={() => void reply(chatId)}>
                  Try again
                </button>
              )}
            </div>
          )}
        </div>
      </div>
      <div className="mx-auto w-full max-w-3xl px-4 pb-4">
        {composer}
        <div className="mt-2 flex flex-wrap items-center justify-center gap-x-3 text-xs text-muted">
          <span>Runs on this PC. Models can make mistakes, so check important facts.</span>
          <ContextUse chatId={chatId} busy={running} />
        </div>
      </div>
    </div>
  );
}
