import type { AttachedFile, ReplyEvent } from '@/types';
import { isPicture, readPicture } from './picture';

export class ApiError extends Error {
  readonly status: number;

  constructor(message: string, status: number) {
    super(message);
    this.status = status;
  }
}

async function failure(response: Response): Promise<Error> {
  const body: unknown = await response.json().catch(() => null);
  const detail = body && typeof body === 'object' && 'detail' in body ? body.detail : null;
  return new ApiError(
    typeof detail === 'string' ? detail : `The request failed (${response.status}).`,
    response.status,
  );
}

async function send(method: string, path: string, body?: unknown, signal?: AbortSignal) {
  let response: Response;
  try {
    response = await fetch(`/api${path}`, {
      method,
      signal,
      headers: body === undefined ? undefined : { 'Content-Type': 'application/json' },
      body: body === undefined ? undefined : JSON.stringify(body),
    });
  } catch (error) {
    if (signal?.aborted) throw error;
    throw new Error("Can't reach Congenial Doodle. Check that its window is still open.");
  }
  if (!response.ok) throw await failure(response);
  return response;
}

async function json<T>(method: string, path: string, body?: unknown, signal?: AbortSignal) {
  const response = await send(method, path, body, signal);
  return (response.status === 204 ? undefined : await response.json()) as T;
}

export const api = {
  get: <T>(path: string, signal?: AbortSignal) => json<T>('GET', path, undefined, signal),
  post: <T>(path: string, body: unknown = {}, signal?: AbortSignal) =>
    json<T>('POST', path, body, signal),
  put: <T>(path: string, body: unknown) => json<T>('PUT', path, body),
  patch: <T>(path: string, body: unknown) => json<T>('PATCH', path, body),
  delete: (path: string) => json<void>('DELETE', path),
};

export async function readFile(file: File): Promise<AttachedFile> {
  if (isPicture(file)) return readPicture(file);
  const query = new URLSearchParams({ name: file.name });
  let response: Response;
  try {
    response = await fetch(`/api/files/read?${query}`, { method: 'POST', body: file });
  } catch {
    // Browsers also fail this way for a folder that was dropped on the page.
    throw new Error("It couldn't be read. Folders can't be attached.");
  }
  if (!response.ok) throw await failure(response);
  return (await response.json()) as AttachedFile;
}

/** Copy a model file into the models folder. `model` is the model it is part of. */
export function addModelFile(
  file: File,
  model: string,
  onProgress: (sent: number) => void,
  signal: AbortSignal,
): Promise<void> {
  // Unlike fetch, this says how far it is, which matters for a file of many gigabytes.
  return new Promise((resolve, reject) => {
    const request = new XMLHttpRequest();
    request.open('POST', `/api/models/add?${new URLSearchParams({ name: file.name, model })}`);
    request.upload.onprogress = (event) => onProgress(event.loaded);
    request.onload = () => {
      if (request.status < 300) return resolve();
      void failure(new Response(request.responseText, { status: request.status })).then(reject);
    };
    request.onerror = () => reject(new Error(`${file.name} couldn't be added.`));
    request.onabort = () => resolve();
    signal.addEventListener('abort', () => request.abort());
    request.send(file);
  });
}

/** Split a stream of bytes into one parsed event per line. */
export async function* readEvents<Event = ReplyEvent>(
  body: ReadableStream<Uint8Array>,
): AsyncGenerator<Event> {
  const reader = body.getReader();
  const decoder = new TextDecoder();
  let buffer = '';
  while (true) {
    const { done, value } = await reader.read();
    buffer += done ? decoder.decode() : decoder.decode(value, { stream: true });
    const lines = buffer.split('\n');
    buffer = lines.pop() ?? '';
    for (const line of lines) if (line) yield JSON.parse(line) as Event;
    if (done) return;
  }
}

export async function* streamReply(
  chatId: number,
  request: {
    content?: string;
    replace_from?: number;
    files?: Omit<AttachedFile, 'tokens'>[];
    continue_reply?: boolean;
    model?: string;
  },
  signal: AbortSignal,
): AsyncGenerator<ReplyEvent> {
  const response = await send('POST', `/chat/${chatId}/reply`, request, signal);
  if (response.body) yield* readEvents(response.body);
}

export async function* streamPicture(
  chatId: number,
  request: { content?: string; replace_from?: number; description?: string; style?: string },
  signal: AbortSignal,
): AsyncGenerator<ReplyEvent> {
  const response = await send('POST', `/chat/${chatId}/picture`, request, signal);
  if (response.body) yield* readEvents(response.body);
}

export async function* streamShortening(
  chatId: number,
  model: string,
  signal: AbortSignal,
): AsyncGenerator<ReplyEvent> {
  const response = await send('POST', `/chat/${chatId}/compact`, { model }, signal);
  if (response.body) yield* readEvents(response.body);
}

export type CheckEvent =
  | { type: 'task'; name: string; passed: boolean; of: number }
  | { type: 'done' }
  | { type: 'error'; error: string };

/** Try a model on a few tasks with files. */
export async function* streamCheck(model: string, signal: AbortSignal): AsyncGenerator<CheckEvent> {
  const response = await send('POST', '/workspaces/check', { model }, signal);
  if (response.body) yield* readEvents<CheckEvent>(response.body);
}

/** Model ids and repository names contain slashes, which must stay slashes. */
export const encodePath = (path: string) => path.split('/').map(encodeURIComponent).join('/');

export const errorText = (error: unknown) =>
  error instanceof Error ? error.message : 'Something went wrong.';
