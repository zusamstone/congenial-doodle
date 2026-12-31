import { cleanup, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import App from './App';

const HUB_MODEL = {
  author: 'acme', downloads: 1200, likes: 3, updated_at: '2026-12-01T00:00:00Z',
  created_at: '2026-12-01T00:00:00Z', gated: false, abilities: [], architecture: 'llama',
  context_length: 8192, params: 8e9, typical_size: 4.9e9,
};
const GIB = 1024 ** 3;
const RESPONSES: Record<string, unknown> = {
  '/api/chat/': [],
  '/api/folders/': [],
  '/api/models/': [],
  '/api/hub/downloads': [],
  '/api/system/engine': { status: 'idle', model: null, installed: false, received: 0, total: 0 },
  '/api/system/hardware': {
    os: 'Windows', cpu_name: 'CPU', ram_total: 16 * GIB, unified_memory: false,
    gpus: [{ name: 'RTX 4060', vendor: 'NVIDIA', vram_total: 8 * GIB }],
    guidance: { gpu_params: 9e9, gpu_size: 5.6e9, max_params: 27e9, max_size: 16e9 },
  },
  '/api/hub/search': {
    models: [
      { ...HUB_MODEL, id: 'acme/small', name: 'small', fit: 'gpu', gpu_share: 1 },
      { ...HUB_MODEL, id: 'acme/split', name: 'split', fit: 'partial', gpu_share: 0.62, abilities: ['pictures'] },
      { ...HUB_MODEL, id: 'acme/huge', name: 'huge', fit: 'too_big', gpu_share: 0.1 },
    ],
    next_cursor: null,
  },
};
const requests: string[] = [];
const bodies: unknown[] = [];

beforeEach(() => {
  requests.length = 0;
  bodies.length = 0;
  vi.stubGlobal('matchMedia', () => ({ matches: false }));
  Element.prototype.scrollTo = () => undefined;
  HTMLDialogElement.prototype.showModal = function () {
    this.open = true;
  };
  vi.stubGlobal('fetch', (url: string, init?: RequestInit) => {
    requests.push(url);
    if (init?.method === 'PUT' || init?.method === 'PATCH') bodies.push(JSON.parse(String(init.body)));
    if (url === '/api/models/load' && !String(init?.body).includes('"force":true')) {
      return Promise.resolve(Response.json({ detail: 'It needs 40 GB.' }, { status: 409 }));
    }
    const path = url.split('?')[0];
    const answer = RESPONSES[`${init?.method} ${path}`] ?? RESPONSES[path];
    // A stream has one event per line, each with a line end.
    return Promise.resolve(new Response(`${JSON.stringify(answer ?? {})}\n`));
  });
});
afterEach(cleanup);

it('opens on a new chat and points to a first model', async () => {
  window.history.pushState({}, '', '/');
  render(<App />);
  expect(screen.getByRole('textbox', { name: 'Message' })).toBeTruthy();
  expect(screen.getByRole('button', { name: 'Send' })).toHaveProperty('disabled', true);
  expect(screen.getByRole('link', { name: 'Find one that suits your PC' })).toBeTruthy();
});

it('gives a message back when there is no model for it', async () => {
  RESPONSES['POST /api/chat/'] = { id: 7, title: 'New chat', created_at: '2026-12-01T00:00:00Z', updated_at: '2026-12-01T00:00:00Z' };
  RESPONSES['/api/chat/7/messages'] = [];
  RESPONSES['/api/chat/7/summaries'] = [];
  window.history.pushState({}, '', '/');
  render(<App />);
  await userEvent.type(screen.getByRole('textbox', { name: 'Message' }), 'A long question{enter}');
  expect(await screen.findByText(/Download a model first/)).toBeTruthy();
  expect(screen.getByRole('textbox', { name: 'Message' })).toHaveProperty('value', 'A long question');
});

it('recommends sizes, hides models that are too big, and sorts', async () => {
  window.history.pushState({}, '', '/discover');
  render(<App />);
  await screen.findByText('small');
  expect(await screen.findByText(/RTX 4060, 8 GB and 16 GB of memory/)).toBeTruthy();
  expect(screen.getByText('Slower, 62% on GPU')).toBeTruthy();
  expect(screen.queryByText('huge')).toBeNull();

  await userEvent.click(screen.getByRole('checkbox', { name: /fit this PC/ }));
  expect(screen.getByText('huge')).toBeTruthy();

  await userEvent.selectOptions(screen.getByRole('combobox', { name: 'Sort by' }), 'downloads');
  await waitFor(() => expect(requests.some((url) => url.includes('sort=downloads'))).toBe(true));

  await userEvent.selectOptions(screen.getByRole('combobox', { name: 'Show' }), 'pictures');
  expect(await screen.findByText('split')).toBeTruthy();
  expect(screen.queryByText('small')).toBeNull();
});

it('asks before loading a model that does not fit', async () => {
  const model = { id: 'a/b/big.gguf', name: 'big', quant: null, size: 4e10, params: null, fit: 'too_big', gpu_share: 0.1 };
  RESPONSES['/api/models/'] = [model];
  RESPONSES['/api/models/load'] = { status: 'ready', model: model.id };
  window.history.pushState({}, '', '/library');
  render(<App />);
  await userEvent.click(await screen.findByRole('button', { name: 'Chat' }));
  expect(await screen.findByText('It needs 40 GB.')).toBeTruthy();
  await userEvent.click(screen.getByRole('button', { name: 'Load anyway' }));
  await waitFor(() => expect(requests.filter((url) => url === '/api/models/load')).toHaveLength(2));
  expect(screen.queryByText('It needs 40 GB.')).toBeNull();
});

it('previews memory, warns, and saves settings for one model', async () => {
  const model = { id: 'a/b/m.gguf', name: 'm', quant: null, size: 4e9, params: null, fit: 'gpu', gpu_share: 1 };
  RESPONSES['/api/models/'] = [model];
  const estimate = { fit: 'gpu', gpu_memory: 6 * GIB, ram_memory: 0, gpu_share: 1 };
  const chosen = {
    context: null, gpu_layers: null, small_cache: null, pictures: null, temperature: null,
  thinking: null,
    max_tokens: null, top_p: null, top_k: null, min_p: null, repeat_penalty: null, seed: null,
    stop: null,
  };
  const info = {
    chosen, defaults: { context: 8192, temperature: 0.7 }, estimate, warning: null,
    layers: 32, max_context: 40960,
  };
  RESPONSES['/api/models/settings'] = info;
  RESPONSES['/api/models/settings/preview'] = info;
  window.history.pushState({}, '', '/library');
  render(<App />);
  await userEvent.click(await screen.findByRole('button', { name: 'Settings for m' }));
  expect(await screen.findByText('32 of 32 layers')).toBeTruthy();
  expect(screen.getByText('Needs about 6 GB graphics memory')).toBeTruthy();
  expect(screen.queryByRole('option', { name: /65,536/ })).toBeNull();

  RESPONSES['/api/models/settings/preview'] = { ...info, warning: 'Too much.' };
  await userEvent.selectOptions(
    screen.getByRole('combobox', { name: 'Conversation length' }), '40960',
  );
  expect(await screen.findByText('Too much.')).toBeTruthy();
  await userEvent.click(screen.getByRole('checkbox', { name: 'Let the app choose' }));
  expect(screen.getByRole('slider', { name: 'Layers on the graphics card' })).toBeTruthy();
  await userEvent.selectOptions(screen.getByRole('combobox', { name: 'Thinking' }), 'off');
  await userEvent.type(screen.getByLabelText('Longest reply'), '900');
  await userEvent.type(screen.getByLabelText('Stop at'), 'END{enter}');
  await userEvent.click(screen.getByRole('button', { name: 'Save' }));
  await waitFor(() => expect(screen.queryByText('Model settings')).toBeNull());
  expect(bodies.at(-1)).toEqual({
    ...chosen, context: 40960, gpu_layers: 32, thinking: 'off', max_tokens: 900, stop: ['END'],
  });
});

it('searches inside chats, and opens the search with Ctrl+K', async () => {
  const chat = { pinned: false, model: null, system_prompt: null, created_at: '2026-12-01T00:00:00Z', updated_at: '2026-12-01T00:00:00Z' };
  RESPONSES['/api/chat/'] = [{ ...chat, id: 1, title: 'Garden' }, { ...chat, id: 2, title: 'Taxes' }];
  RESPONSES['/api/chat/search'] = [{ chat_id: 1, snippet: '...more zucchini...' }];
  window.history.pushState({}, '', '/');
  render(<App />);
  expect(await screen.findByText('Taxes')).toBeTruthy();
  await userEvent.keyboard('{Control>}k{/Control}');
  await waitFor(() => expect(document.activeElement).toBe(screen.getByRole('searchbox')));
  await userEvent.keyboard('zucchini');
  expect(await screen.findByText('...more zucchini...')).toBeTruthy();
  expect(screen.queryByText('Taxes')).toBeNull();
});

it('attaches a file, warns when it is too long, and removes it', async () => {
  RESPONSES['/api/system/engine'] = { status: 'ready', model: 'm', context: 4096, installed: true };
  RESPONSES['/api/files/read'] = { name: 'book.txt', text: 'long', tokens: 30000 };
  window.history.pushState({}, '', '/');
  render(<App />);
  await userEvent.upload(screen.getByLabelText('Files'), new File(['long'], 'book.txt'));
  expect(await screen.findByText('book.txt')).toBeTruthy();
  expect(await screen.findByText(/about 45 pages long/)).toBeTruthy();
  await userEvent.click(screen.getByRole('button', { name: 'Remove book.txt' }));
  expect(screen.queryByText('book.txt')).toBeNull();
});

it('shows where a chat was shortened, and shortens on request', async () => {
  const message = { thinking_content: null, tokens: 1, created_at: '2026-12-01T00:00:00Z' };
  const summary = { id: 1, until: 2, text: 'They talked about beans.', created_at: '2026-12-01T00:00:00Z' };
  RESPONSES['/api/chat/1/messages'] = [
    { ...message, id: 1, role: 'user', content: 'One', extra: null },
    { ...message, id: 2, role: 'assistant', content: 'First', extra: null },
    { ...message, id: 3, role: 'user', content: 'Two', extra: null },
    { ...message, id: 4, role: 'assistant', content: 'Second', extra: null },
    { ...message, id: 5, role: 'user', content: 'Three', extra: null },
    { ...message, id: 6, role: 'assistant', content: 'Third', extra: { context_used: 1024 } },
  ];
  RESPONSES['/api/chat/1/summaries'] = [summary];
  RESPONSES['/api/chat/1/compact'] = {
    type: 'shortened', summary: { ...summary, id: 2, until: 4, text: 'Beans, and then peas.' },
  };
  window.history.pushState({}, '', '/chat/1');
  render(<App />);
  expect(await screen.findByText('They talked about beans.')).toBeTruthy();
  expect(await screen.findByText('25% of the conversation length used')).toBeTruthy();
  await userEvent.click(screen.getByRole('button', { name: 'Shorten now' }));
  expect(await screen.findByText('Beans, and then peas.')).toBeTruthy();
  expect(screen.getByText('One')).toBeTruthy();
  expect(screen.queryByRole('button', { name: 'Shorten now' })).toBeNull();
});

it('shows chats in their folders, and closes a folder', async () => {
  const chat = { pinned: false, model: null, system_prompt: null, created_at: '', updated_at: '2026-12-01T00:00:00Z' };
  RESPONSES['/api/chat/'] = [
    { ...chat, id: 1, title: 'Taxes', folder_id: 5 },
    { ...chat, id: 2, title: 'Beans', folder_id: null },
  ];
  RESPONSES['/api/folders/'] = [{ id: 5, name: 'Work' }];
  window.history.pushState({}, '', '/');
  render(<App />);
  const folder = await screen.findByRole('region', { name: 'Work' });
  await waitFor(() => expect(folder.textContent).toContain('Taxes'));
  expect(folder.textContent).not.toContain('Beans');
  await userEvent.click(screen.getByRole('button', { name: /^Work/ }));
  expect(screen.queryByText('Taxes')).toBeNull();
  // Searching still finds what a closed folder holds.
  await userEvent.type(screen.getByRole('searchbox'), 'tax');
  expect(screen.getByText('Taxes')).toBeTruthy();
  RESPONSES['/api/chat/'] = [];
  RESPONSES['/api/folders/'] = [];
  localStorage.clear();
});

it('changes the look at once, and remembers it', async () => {
  RESPONSES['/api/system/settings'] = {
    context: 8192, temperature: 0.7, system_prompt: '', models_dir: null, models_path: '',
    unload_after: 30, other_apps: false, compact: false, compact_share: 0.8, compact_tokens: null,
    compact_prompt: '', default_compact_prompt: '',
  };
  window.history.pushState({}, '', '/settings');
  render(<App />);
  const root = document.documentElement;
  await userEvent.click(screen.getByRole('radio', { name: 'Sepia' }));
  await userEvent.click(screen.getByRole('radio', { name: 'Dark' }));
  await userEvent.click(screen.getByRole('radio', { name: 'Large' }));
  expect(root.dataset.scheme).toBe('sepia');
  expect(root.classList.contains('dark')).toBe(true);
  expect(root.style.getPropertyValue('--reading-size')).toBe('1.125rem');

  cleanup();
  render(<App />);
  expect(screen.getByRole('radio', { name: 'Sepia' })).toHaveProperty('checked', true);
  expect(screen.getByRole('radio', { name: 'Large' })).toHaveProperty('checked', true);
  localStorage.clear();
});

it('starts a message for someone who has no question yet', async () => {
  RESPONSES['/api/models/'] = [
    { id: 'a/b/m.gguf', name: 'm', quant: null, size: 4e9, params: null, fit: 'gpu', gpu_share: 1 },
  ];
  window.history.pushState({}, '', '/');
  render(<App />);
  await userEvent.click(await screen.findByRole('button', { name: 'Ideas' }));
  await userEvent.type(screen.getByRole('textbox', { name: 'Message' }), 'a party');
  expect(screen.getByDisplayValue('Give me ten ideas for a party')).toBeTruthy();
  RESPONSES['/api/models/'] = [];
});

it('keeps an edited user message open when no model can load', async () => {
  const message = { thinking_content: null, tokens: 1, created_at: '2026-12-01T00:00:00Z' };
  RESPONSES['/api/chat/9/messages'] = [
    { ...message, id: 1, role: 'user', content: 'Original', extra: null },
  ];
  RESPONSES['/api/chat/9/summaries'] = [];
  const engine = RESPONSES['/api/system/engine'];
  RESPONSES['/api/system/engine'] = { status: 'idle', model: null, installed: false, received: 0, total: 0 };
  window.history.pushState({}, '', '/chat/9');
  render(<App />);
  await screen.findByText('Original');
  await userEvent.click(screen.getByRole('button', { name: 'Edit' }));
  const box = screen.getByRole('textbox', { name: 'Edit message' });
  await userEvent.clear(box);
  await userEvent.type(box, 'Edited question');
  await userEvent.click(within(box.parentElement!).getByRole('button', { name: 'Send' }));
  expect(await screen.findByText(/Download a model first/)).toBeTruthy();
  expect(screen.getByRole('textbox', { name: 'Edit message' })).toHaveProperty('value', 'Edited question');
  RESPONSES['/api/system/engine'] = engine;
});

it('skips the initial duplicate preview and resets Creativity individually', async () => {
  const model = { id: 'a/b/m.gguf', name: 'm', quant: null, size: 4e9, params: null, fit: 'gpu', gpu_share: 1 };
  const chosen = {
    context: null, gpu_layers: null, small_cache: null, pictures: null, temperature: 0.2,
    thinking: null, max_tokens: null, top_p: null, top_k: null, min_p: null,
    repeat_penalty: null, seed: null, stop: null,
  };
  RESPONSES['/api/models/'] = [model];
  RESPONSES['/api/models/settings'] = {
    chosen, defaults: { context: 8192, temperature: 0.7, top_p: 0.95 },
    estimate: { fit: 'gpu', gpu_memory: 4 * GIB, ram_memory: 0, gpu_share: 1 },
    warning: null, layers: 32, max_context: 40960,
  };
  window.history.pushState({}, '', '/library');
  render(<App />);
  await userEvent.click(await screen.findByRole('button', { name: 'Settings for m' }));
  await screen.findByText('32 of 32 layers');
  await new Promise((resolve) => setTimeout(resolve, 200));
  expect(requests.filter((url) => url.startsWith('/api/models/settings/preview'))).toHaveLength(0);

  await userEvent.click(screen.getByRole('button', { name: 'Use your usual setting (0.7)' }));
  await userEvent.click(screen.getByRole('button', { name: 'Save' }));
  await waitFor(() => expect(screen.queryByText('Model settings')).toBeNull());
  expect(bodies.at(-1)).toMatchObject({ temperature: null });
  RESPONSES['/api/models/'] = [];
});

it('saves and removes a Hugging Face token in Settings', async () => {
  const base = {
    context: 8192, temperature: 0.7, system_prompt: '', models_dir: null, models_path: '',
    unload_after: 30, other_apps: false, compact: false, compact_share: 0.8, compact_tokens: null,
    compact_prompt: '', default_compact_prompt: '', has_hf_token: false, hf_token_from_env: false,
  };
  RESPONSES['/api/system/settings'] = base;
  RESPONSES['PATCH /api/system/settings'] = { ...base, has_hf_token: true };
  window.history.pushState({}, '', '/settings');
  render(<App />);
  const input = await screen.findByLabelText('Hugging Face token');
  await userEvent.type(input, 'hf_test_token');
  await userEvent.click(screen.getByRole('button', { name: 'Save token' }));
  await waitFor(() => expect(bodies).toEqual([{ hf_token: 'hf_test_token' }]));
  expect(await screen.findByText(/A token is saved for gated models/)).toBeTruthy();

  RESPONSES['PATCH /api/system/settings'] = base;
  await userEvent.click(screen.getByRole('button', { name: 'Remove token' }));
  await waitFor(() => expect(bodies).toEqual([{ hf_token: 'hf_test_token' }, { hf_token: '' }]));
  expect(await screen.findByText(/Only needed for models that ask you to accept terms/)).toBeTruthy();
  delete RESPONSES['/api/system/settings'];
  delete RESPONSES['PATCH /api/system/settings'];
});
