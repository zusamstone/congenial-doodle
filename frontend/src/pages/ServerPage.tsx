import { useCallback, useEffect, useState, type ReactNode } from 'react';
import { Activity, Check, ChevronDown, CircleStop, Copy, Cpu, Play, ScrollText, Server, Square, Trash2, type LucideIcon } from 'lucide-react';
import clsx from 'clsx';
import { Link } from 'react-router-dom';
import { ConfirmDialog } from '@/components/ConfirmDialog';
import { useApp } from '@/state/app';
import type { ServerLogEntry, ServerRecord, ServerState, Settings } from '@/types';
import { api, errorText } from '@/utils/api';
import { describeMemory, formatFileSize, modelName } from '@/utils/format';

const RECORDS: [ServerRecord, string, string][] = [
  ['off', "Don't record", 'Nothing is kept once a request has ended.'],
  ['requests', 'Requests only', 'When, which app and model, how long it took, and errors. Not what was written.'],
  ['text', 'Requests and their text', 'Also the last question of each request and its answer, which can be private.'],
];

function Section({ title, icon: Icon, action, children }: {
  title: string;
  icon: LucideIcon;
  action?: ReactNode;
  children: ReactNode;
}) {
  return (
    <section aria-label={title}>
      <div className="mb-2 flex min-h-8 items-center justify-between gap-3">
        <h2 className="flex items-center gap-2 font-semibold">
          <Icon className="size-4 text-accent" aria-hidden="true" />
          {title}
        </h2>
        {action}
      </div>
      <div className="card space-y-5 p-5">{children}</div>
    </section>
  );
}

const what = (path: string) =>
  path === '/v1/chat/completions' ? 'Chat' : path === '/v1/models' ? 'List of models' : path;

function outcome(entry: ServerLogEntry): { text: string; bad: boolean } {
  if (entry.status !== null && entry.status >= 400) return { text: `Refused (${entry.status})`, bad: true };
  if (entry.error) return { text: 'Failed', bad: true };
  if (entry.stopped) return { text: 'Stopped early', bad: false };
  return { text: 'Answered', bad: false };
}

function Entry({ entry }: { entry: ServerLogEntry }) {
  const { text, bad } = outcome(entry);
  const time = new Date(entry.time * 1000);
  const line = (
    <>
      <span className="font-medium">{entry.app}</span>
      <span>{what(entry.path)}</span>
      {entry.model && <span className="break-all text-muted">asked for {modelName(entry.model)}</span>}
      <span className={bad ? 'text-bad' : 'text-muted'}>{text}</span>
      <span className="ml-auto text-xs text-muted">
        {entry.tokens !== null && `${entry.tokens.toLocaleString('en')} tokens, `}
        {entry.seconds} s,{' '}
        <time dateTime={time.toISOString()}>
          {time.toLocaleString('en', { month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit' })}
        </time>
      </span>
    </>
  );
  const row = 'flex flex-wrap items-baseline gap-x-3 gap-y-1';
  return (
    <li className="py-2.5 text-sm">
      {entry.question || entry.answer ? (
        <details className="group">
          <summary className={row}>
            <ChevronDown className="size-4 shrink-0 -rotate-90 self-center text-muted group-open:rotate-0" aria-hidden="true" />
            {line}
          </summary>
          <dl className="mt-2 space-y-2 rounded-lg bg-panel p-3 select-text">
            {[['Question', entry.question], ['Answer', entry.answer]].map(
              ([name, said]) =>
                said && (
                  <div key={name}>
                    <dt className="text-xs text-muted">{name}</dt>
                    <dd className="max-h-60 overflow-y-auto break-words whitespace-pre-wrap">{said}</dd>
                  </div>
                ),
            )}
          </dl>
        </details>
      ) : (
        <div className={row}>{line}</div>
      )}
      {entry.error && <p className="mt-1 text-xs text-bad">{entry.error}</p>}
    </li>
  );
}

export function ServerPage() {
  const { engine, unloadModel, stopOtherUse } = useApp();
  const [settings, setSettings] = useState<Settings | null>(null);
  const [server, setServer] = useState<ServerState | null>(null);
  const [log, setLog] = useState<ServerLogEntry[]>([]);
  const [port, setPort] = useState('');
  const [busy, setBusy] = useState(false);
  const [copied, setCopied] = useState(false);
  const [clearing, setClearing] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const refresh = useCallback(async () => setServer(await api.get<ServerState>('/server/')), []);

  useEffect(() => {
    api
      .get<Settings>('/system/settings')
      .then((found) => {
        setSettings(found);
        setPort(String(found.server_port));
      })
      .catch((caught) => setError(errorText(caught)));
  }, []);

  useEffect(() => {
    const poll = () => void refresh().catch(() => undefined);
    poll();
    const timer = window.setInterval(poll, 1500);
    return () => window.clearInterval(timer);
  }, [refresh]);

  // The log only changes when its size does.
  const size = server?.log_size;
  useEffect(() => {
    if (size === undefined) return;
    api.get<ServerLogEntry[]>('/server/log').then(setLog).catch(() => undefined);
  }, [size]);

  /** Do something, and show what came of it or why it didn't work. */
  const attempt = async (work: () => Promise<unknown>) => {
    setBusy(true);
    setError(null);
    try {
      await work();
    } catch (caught) {
      setError(errorText(caught));
    }
    await refresh().catch(() => undefined);
    setBusy(false);
  };
  const save = (changes: Partial<Settings>) =>
    attempt(async () => setSettings(await api.patch<Settings>('/system/settings', changes)));

  if (!settings || !server) {
    return error && <p role="alert" className="p-5 text-sm text-bad">{error}</p>;
  }

  const address = `http://127.0.0.1:${settings.server_port}/v1`;
  const wanted = Number(port);
  const portIsFine = Number.isInteger(wanted) && wanted >= 1024 && wanted <= 65535;
  const ready = engine?.status === 'ready' && engine.model;
  const problem = error ?? server.error;

  const copy = () =>
    attempt(async () => {
      await navigator.clipboard.writeText(address);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 2000);
    });

  return (
    <div className="h-full overflow-y-auto">
      <div className="mx-auto max-w-2xl space-y-7 px-5 pt-3 pb-16">
        <div>
          <h1 className="text-xl font-semibold">Local server</h1>
          <p className="mt-1 text-sm text-muted">
            Lets other programs on this PC, such as code editors, use your models the way they would
            use OpenAI's. Other PCs and websites can't reach it.
          </p>
        </div>

        <Section title="Server" icon={Server}>
          <div className="flex items-center justify-between gap-4">
            <p role="status" className="flex items-center gap-2.5 font-medium">
              <span className={clsx('size-2.5 rounded-full', server.running ? 'bg-good' : 'border border-muted')} />
              {server.running ? 'Running' : 'Stopped'}
            </p>
            {server.running ? (
              <button className="btn-plain" disabled={busy} onClick={() => void save({ other_apps: false })}>
                <Square className="size-4" /> Stop
              </button>
            ) : (
              <button className="btn-primary" disabled={busy} onClick={() => void save({ other_apps: true })}>
                <Play className="size-4" /> Start
              </button>
            )}
          </div>
          {problem && <p role="alert" className="text-sm text-bad">{problem}</p>}
          <div className="space-y-1.5">
            <p className="text-sm font-medium">Address for the other app</p>
            <div className="flex items-center gap-2">
              <code className="min-w-0 flex-1 rounded-lg bg-hover px-3 py-2 text-sm break-all select-all">{address}</code>
              <button className="btn-plain" onClick={() => void copy()}>
                {copied ? <Check className="size-4" /> : <Copy className="size-4" />}
                {copied ? 'Copied' : 'Copy'}
              </button>
            </div>
            <p className="text-xs text-muted">
              If the app asks for a key, any text works. If it names one of your models, that one gets
              loaded. Any other name uses the model that is loaded. Your chats go first and keep their
              models, so an app that needs another model waits until 2 minutes after your last reply.
            </p>
          </div>
          <form
            className="space-y-1.5"
            onSubmit={(event) => {
              event.preventDefault();
              void save({ server_port: wanted });
            }}
          >
            <label htmlFor="server-port" className="block text-sm font-medium">Port</label>
            <div className="flex gap-2">
              <input
                id="server-port"
                className="field w-28"
                inputMode="numeric"
                value={port}
                aria-invalid={!portIsFine}
                onChange={(event) => setPort(event.target.value.trim())}
              />
              <button className="btn-plain" disabled={busy || !portIsFine || wanted === settings.server_port}>
                Change
              </button>
            </div>
            <p className={clsx('text-xs', portIsFine ? 'text-muted' : 'text-bad')}>
              {portIsFine
                ? 'It stays the same until you change it. Then the other apps need the new address.'
                : 'Enter a number from 1024 to 65535.'}
            </p>
          </form>
          <p className="text-xs text-muted">
            A server that is running starts again with Congenial Doodle, and stops when you close it.
          </p>
        </Section>

        <Section title="Loaded model" icon={Cpu}>
          {ready ? (
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div className="min-w-0">
                <p className="font-medium break-all">{modelName(ready)}</p>
                <p className="mt-0.5 text-xs text-muted">
                  {[
                    engine.memory && describeMemory(engine.memory.gpu, engine.memory.ram),
                    engine.context && `looks back on ${engine.context.toLocaleString('en')} tokens`,
                  ].filter(Boolean).join(', ')}
                </p>
              </div>
              <button className="btn-plain" disabled={busy} onClick={() => void attempt(unloadModel)}>
                Unload
              </button>
            </div>
          ) : engine?.status === 'loading' && engine.model ? (
            <p className="text-sm">Loading {modelName(engine.model)}</p>
          ) : (
            <p className="text-sm text-muted">
              No model is loaded. One loads when an app asks for it, or{' '}
              <Link className="text-accent hover:underline" to="/library">choose one yourself</Link>.
            </p>
          )}
          <p className="text-xs text-muted">One model is loaded at a time, for your chats and for other apps.</p>
        </Section>

        <Section title="Right now" icon={Activity}>
          {engine?.card?.kind === 'app' && engine.card.can_stop && (
            <div className="flex items-center justify-between gap-3 text-sm">
              <p>{engine.card.label} is using {engine.card.model ? modelName(engine.card.model) : 'the model'}.</p>
              <button className="btn-plain" disabled={busy} onClick={() => void attempt(stopOtherUse)}>
                <CircleStop className="size-4" /> Stop it
              </button>
            </div>
          )}
          {server.current.length === 0 ? (
            <p className="text-sm text-muted">No app is asking anything.</p>
          ) : (
            <ul className="space-y-2.5 text-sm">
              {server.current.map((asked) => (
                <li key={asked.id} className="flex flex-wrap items-baseline gap-x-3">
                  <span className="font-medium">{asked.app}</span>
                  {asked.model && <span className="break-all text-muted">asked for {modelName(asked.model)}</span>}
                  <span className="ml-auto text-xs text-muted">
                    {asked.waiting ? 'Waiting for its turn' : asked.writing ? 'Getting its answer' : 'Working on it'},{' '}
                    {Math.round(asked.seconds)} s
                  </span>
                </li>
              ))}
            </ul>
          )}
        </Section>

        <Section
          title="Log"
          icon={ScrollText}
          action={
            <button className="btn-plain" disabled={busy || !server.log_size} onClick={() => setClearing(true)}>
              <Trash2 className="size-4" /> Delete log
            </button>
          }
        >
          <fieldset className="space-y-3">
            <legend className="mb-2 text-sm font-medium">What to record</legend>
            {RECORDS.map(([value, name, hint]) => (
              <label key={value} className="flex cursor-pointer items-start gap-3 text-sm">
                <input
                  type="radio"
                  name="record"
                  className="mt-0.5 size-4 accent-accent"
                  checked={settings.server_log === value}
                  onChange={() => {
                    // Shown at once. If it can't be saved, the choice goes back.
                    setSettings({ ...settings, server_log: value });
                    void attempt(async () => {
                      try {
                        setSettings(await api.patch<Settings>('/system/settings', { server_log: value }));
                      } catch (caught) {
                        setSettings(settings);
                        throw caught;
                      }
                    });
                  }}
                />
                <span>
                  {name}
                  <span className="block text-xs text-muted">{hint}</span>
                </span>
              </label>
            ))}
          </fieldset>
          <p className="text-xs text-muted">
            Your own chats are never in this log. It stays on this PC, in{' '}
            <span className="break-all select-text">{server.log_path}</span>
            {server.log_size > 0 && ` (${formatFileSize(server.log_size)})`}. Above 10 MB, the oldest
            requests are removed.
          </p>
          {log.length > 0 && (
            <ul className="divide-y border-t">
              {log.map((entry, index) => (
                <Entry key={`${entry.time}-${log.length - index}`} entry={entry} />
              ))}
            </ul>
          )}
        </Section>
      </div>
      {clearing && (
        <ConfirmDialog
          title="Delete the log?"
          message="Every recorded request is deleted from this PC for good."
          confirm="Delete"
          onConfirm={() => {
            setClearing(false);
            void attempt(() => api.delete('/server/log'));
          }}
          onCancel={() => setClearing(false)}
        />
      )}
    </div>
  );
}
