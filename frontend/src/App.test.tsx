import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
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
/** Set to hold back the answer to loading a model. */
let gate: Promise<void> | null = null;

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
    if (['/api/models/load', '/api/hub/downloads'].includes(url) && init?.method === 'POST') bodies.push(JSON.parse(String(init?.body)));
    const fits = String(init?.body).includes('second-4B') || String(init?.body).includes('"force":true');
    if (url === '/api/models/load' && !fits) {
      return Promise.resolve(Response.json({ detail: 'It needs 40 GB.' }, { status: 409 }));
    }
    if (url === '/api/models/load' && gate) return gate.then(() => Response.json(RESPONSES[url]));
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

  await userEvent.click(screen.getByRole('button', { name: 'Sees pictures' }));
  expect(await screen.findByText('split')).toBeTruthy();
  expect(screen.queryByText('small')).toBeNull();

  // Several filters together ask for models that can do all of it.
  await userEvent.click(screen.getByRole('button', { name: 'Uses tools' }));
  expect(await screen.findByText('No models match.')).toBeTruthy();
  await userEvent.click(screen.getByRole('button', { name: 'Sees pictures' }));
  await userEvent.click(screen.getByRole('button', { name: 'Uses tools' }));
  expect(await screen.findByText('small')).toBeTruthy();
});

it('says which abilities of a model work in chats here', async () => {
  RESPONSES['/api/hub/models/acme/split'] = {
    ...HUB_MODEL, id: 'acme/split', name: 'split', fit: 'gpu', gpu_share: 1, license: null,
    url: 'https://huggingface.co/acme/split', variants: [], abilities: ['pictures', 'tools', 'sound'],
  };
  window.history.pushState({}, '', '/discover?model=acme%2Fsplit');
  render(<App />);
  const list = (await screen.findByRole('heading', { name: 'What it can do' })).parentElement!;
  const [pictures, tools, sound] = within(list).getAllByRole('listitem');
  expect(pictures.textContent).not.toContain('Not in chats here yet');
  expect(tools.textContent).not.toContain('Not in chats here yet');
  expect(sound.textContent).toContain('Not in chats here yet');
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
    context: null, gpu_layers: null, small_cache: null, pictures: null, expert_cache: null, temperature: null,
  thinking: null,
    max_tokens: null, top_p: null, top_k: null, min_p: null, repeat_penalty: null, seed: null,
    stop: null,
  };
  const info = {
    chosen, defaults: { context: 8192, temperature: 0.7 }, estimate, warning: null,
    layers: 32, max_context: 40960, gpu_total: 8 * GIB, ram_total: 32 * GIB, thinks: true,
    lengths: [8192, 32768, 40960].map((tokens) => ({ tokens, fit: 'partial', gpu_share: tokens > 8192 ? 0.5 : 0.75 })),
  };
  RESPONSES['/api/models/settings'] = info;
  RESPONSES['/api/models/settings/preview'] = info;
  window.history.pushState({}, '', '/library');
  render(<App />);
  await userEvent.click(await screen.findByRole('button', { name: 'Settings for m' }));
  expect(await screen.findByText('32 of 32 layers fit')).toBeTruthy();
  expect(screen.getByText('6.0 of 8 GB')).toBeTruthy();
  expect(screen.queryByRole('option', { name: /65,536/ })).toBeNull();

  RESPONSES['/api/models/settings/preview'] = { ...info, warning: 'Too much.' };
  await userEvent.selectOptions(
    screen.getByRole('combobox', { name: 'Conversation length' }), '40960',
  );
  expect(await screen.findByText('Too much.')).toBeTruthy();
  expect(screen.getByRole('option', { name: '32,768 tokens, about 49 pages, 50% on the card' })).toBeTruthy();
  await userEvent.click(screen.getByRole('radio', { name: '3 GB' }));
  expect(screen.getByText('You changed 2 settings')).toBeTruthy();
  expect(screen.queryByRole('switch', { name: 'Let the app choose the layers' })).toBeNull();
  await userEvent.click(screen.getByRole('switch', { name: 'Advanced settings' }));
  await userEvent.click(screen.getByRole('switch', { name: 'Let the app choose the layers' }));
  expect(screen.getByRole('slider', { name: 'Layers on the graphics card' })).toBeTruthy();
  await userEvent.selectOptions(screen.getByRole('combobox', { name: 'Thinking' }), 'off');
  await userEvent.selectOptions(screen.getByRole('combobox', { name: 'Longest reply' }), 'About a page');
  await userEvent.type(screen.getByLabelText('Stop at'), 'END{enter}');
  await userEvent.click(screen.getByRole('button', { name: 'Save' }));
  await waitFor(() => expect(screen.queryByText('Model settings')).toBeNull());
  expect(bodies.at(-1)).toEqual({
    ...chosen, context: 40960, gpu_layers: 32, gpu_free: 3, thinking: 'off', max_tokens: 1000, stop: ['END'],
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

const LOCAL = [
  { id: 'a/b/first-1B.gguf', name: 'first-1B', quant: null, size: 1e9, params: null, fit: 'gpu', gpu_share: 1 },
  { id: 'lm-studio:/c/d/second-4B.gguf', name: 'second-4B', quant: null, size: 3e9, params: null, fit: 'gpu', gpu_share: 1, from_lm_studio: true },
];

it('switches the model with the keyboard alone', async () => {
  RESPONSES['/api/models/'] = LOCAL;
  RESPONSES['/api/models/load'] = { status: 'ready', model: LOCAL[1].id };
  window.history.pushState({}, '', '/');
  render(<App />);
  await waitFor(() => expect(requests).toContain('/api/models/'));
  await userEvent.keyboard('{Control>}m{/Control}');
  const search = await screen.findByRole('textbox', { name: 'Find one of your models' });
  expect(document.activeElement).toBe(search);
  expect(screen.getByText(/from LM Studio/)).toBeTruthy();
  await userEvent.keyboard('sec 4b{enter}');
  await waitFor(() => expect(bodies).toContainEqual({ model: LOCAL[1].id, force: false }));
  expect(screen.queryByRole('textbox', { name: 'Find one of your models' })).toBeNull();
});

it('does not offer to delete a model of LM Studio', async () => {
  RESPONSES['/api/models/'] = LOCAL;
  window.history.pushState({}, '', '/library');
  render(<App />);
  expect(await screen.findByRole('button', { name: 'Delete first-1B' })).toBeTruthy();
  expect(screen.getByText('From LM Studio')).toBeTruthy();
  expect(screen.queryByRole('button', { name: 'Delete second-4B' })).toBeNull();
});

it('uses saved instructions with their style', async () => {
  const chat = { id: 8, title: 'Tutor', pinned: false, folder_id: null, model: null, system_prompt: null, created_at: '2026-12-01T00:00:00Z', updated_at: '2026-12-01T00:00:00Z' };
  RESPONSES['/api/chat/'] = [chat];
  RESPONSES['/api/chat/8/messages'] = [];
  RESPONSES['/api/chat/8/summaries'] = [];
  RESPONSES['/api/chat/8/style'] = { temperature: null, thinking: null, max_tokens: null };
  RESPONSES['/api/system-prompts/'] = [
    { id: 1, name: 'Editor', prompt: 'Fix my text', default_settings: { temperature: 0.2, thinking: 'off', max_tokens: null } },
  ];
  window.history.pushState({}, '', '/chat/8');
  render(<App />);
  await userEvent.click(await screen.findByRole('button', { name: 'Instructions for this chat' }));
  await userEvent.selectOptions(await screen.findByRole('combobox', { name: 'Saved instructions' }), 'Editor');
  expect(screen.getByRole('slider', { name: 'Creativity' })).toHaveProperty('value', '0.2');
  await userEvent.click(screen.getByRole('button', { name: 'Save' }));
  await waitFor(() =>
    expect(bodies).toContainEqual({ temperature: 0.2, thinking: 'off', max_tokens: null }),
  );
  RESPONSES['/api/chat/'] = [];
});

it('keeps the creativity of a chat for its own model, also when another one is loaded', async () => {
  const chat = { id: 8, title: 'Tutor', pinned: false, folder_id: null, model: 'a/b/gemma 3.gguf', system_prompt: null, created_at: '2026-12-01T00:00:00Z', updated_at: '2026-12-01T00:00:00Z' };
  const before = RESPONSES['/api/system/engine'];
  RESPONSES['/api/system/engine'] = { status: 'ready', model: LOCAL[0].id, installed: true };
  RESPONSES['/api/models/'] = [...LOCAL, { ...LOCAL[0], id: 'a/b/gemma 3.gguf', name: 'gemma 3' }];
  RESPONSES['/api/chat/'] = [chat];
  RESPONSES['/api/chat/8/messages'] = [];
  RESPONSES['/api/chat/8/summaries'] = [];
  RESPONSES['/api/chat/8/style'] = { temperature: null, thinking: null, max_tokens: null };
  RESPONSES['/api/models/settings'] = { defaults: { context: 8192, temperature: 1, top_p: 0.95 } };
  window.history.pushState({}, '', '/chat/8');
  render(<App />);
  await screen.findByRole('button', { name: 'gemma 3' });
  await userEvent.click(screen.getByRole('button', { name: 'Instructions for this chat' }));
  expect(await screen.findByText(/remembered for this chat and for gemma 3/)).toBeTruthy();
  // Until a number is chosen, the slider stands at what the model would use.
  expect(await screen.findByText("1, the model's own")).toBeTruthy();
  fireEvent.change(screen.getByRole('slider', { name: 'Creativity' }), { target: { value: '0.9' } });
  expect(screen.getByText('0.9, for this chat')).toBeTruthy();
  await userEvent.click(screen.getByRole('button', { name: "Use the model's own (1)" }));
  expect(screen.getByText("1, the model's own")).toBeTruthy();
  fireEvent.change(screen.getByRole('slider', { name: 'Creativity' }), { target: { value: '0.9' } });
  await userEvent.click(screen.getByRole('button', { name: 'Save' }));
  await waitFor(() => expect(bodies).toContainEqual({ temperature: 0.9, thinking: null, max_tokens: null }));
  const asked = requests.filter((url) => url.startsWith('/api/chat/8/style'));
  expect(new Set(asked)).toEqual(new Set(['/api/chat/8/style?model=a%2Fb%2Fgemma+3.gguf']));
  delete RESPONSES['/api/models/settings'];
  RESPONSES['/api/chat/'] = [];
  RESPONSES['/api/models/'] = [];
  RESPONSES['/api/system/engine'] = before;
});

it('writes a reply again with another model', async () => {
  const at = '2026-12-01T00:00:00Z';
  RESPONSES['/api/models/'] = LOCAL;
  RESPONSES['/api/models/load'] = { status: 'ready', model: LOCAL[1].id };
  RESPONSES['/api/chat/9/messages'] = [
    { id: 1, role: 'user', content: 'Hi', thinking_content: null, tokens: null, extra: null, created_at: at },
    { id: 2, role: 'assistant', content: 'Hello', thinking_content: null, tokens: 2, extra: { model: LOCAL[0].id }, created_at: at },
  ];
  RESPONSES['/api/chat/9/summaries'] = [];
  RESPONSES['/api/chat/9/reply'] = { type: 'done', message: null };
  window.history.pushState({}, '', '/chat/9');
  render(<App />);
  await userEvent.click(await screen.findByRole('button', { name: 'Try another model' }));
  await userEvent.click(screen.getByRole('button', { name: /second-4B.*GB/ }));
  await waitFor(() => expect(requests).toContain('/api/chat/9/reply'));
  expect(requests.indexOf('/api/models/load')).toBeLessThan(requests.indexOf('/api/chat/9/reply'));
});

it('waits for the chosen model when a message is sent while it loads', async () => {
  let open = () => {};
  gate = new Promise((resolve) => (open = resolve));
  bodies.length = 0;
  RESPONSES['/api/models/'] = LOCAL;
  RESPONSES['/api/models/load'] = { status: 'ready', model: LOCAL[1].id };
  RESPONSES['/api/chat/7/reply'] = { type: 'done', message: null };
  window.history.pushState({}, '', '/');
  render(<App />);
  await waitFor(() => expect(requests).toContain('/api/models/'));
  await userEvent.keyboard('{Control>}m{/Control}');
  await userEvent.click(await screen.findByRole('button', { name: /second-4B.*GB/ }));
  await userEvent.type(screen.getByRole('textbox', { name: 'Message' }), 'Hi{enter}');
  await waitFor(() => expect(requests).toContain('/api/chat/'));
  await new Promise((resolve) => setTimeout(resolve, 50));
  expect(requests).not.toContain('/api/chat/7/reply');
  open();
  await waitFor(() => expect(requests).toContain('/api/chat/7/reply'));
  expect(bodies.filter((body) => JSON.stringify(body).includes('"force"'))).toHaveLength(1);
  gate = null;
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
    context: null, gpu_layers: null, small_cache: null, pictures: null, expert_cache: null, temperature: 0.2,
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
  await screen.findByText('0.2, focused');
  await new Promise((resolve) => setTimeout(resolve, 200));
  expect(requests.filter((url) => url.startsWith('/api/models/settings/preview'))).toHaveLength(0);

  await userEvent.click(screen.getByRole('button', { name: 'Use the usual 0.7' }));
  await userEvent.click(screen.getByRole('button', { name: 'Save' }));
  await waitFor(() => expect(screen.queryByText('Model settings')).toBeNull());
  expect(bodies.at(-1)).toMatchObject({ temperature: null });
  RESPONSES['/api/models/'] = [];
});

it("shows what a model's maker recommends, and warns about a file with no chat format", async () => {
  const model = { id: 'a/b/m.gguf', name: 'm', quant: null, size: 4e9, params: null, fit: 'gpu', gpu_share: 1 };
  const chosen = {
    context: null, gpu_layers: null, small_cache: null, pictures: null, temperature: null,
    thinking: null, max_tokens: null, top_p: null, top_k: null, min_p: null,
    repeat_penalty: null, seed: null, stop: null,
  };
  RESPONSES['/api/models/'] = [model];
  RESPONSES['/api/models/settings'] = {
    chosen, defaults: { context: 4096, temperature: 1, top_p: 0.95, top_k: 64, min_p: 0.05, repeat_penalty: 1 },
    recommended: { temperature: 1, top_k: 64 }, chat_format: false,
    estimate: { fit: 'gpu', gpu_memory: 4 * GIB, ram_memory: 0, gpu_share: 1 },
    warning: null, layers: 32, max_context: 4096,
  };
  window.history.pushState({}, '', '/library');
  render(<App />);
  await userEvent.click(await screen.findByRole('button', { name: 'Settings for m' }));
  expect(await screen.findByText('1, varied')).toBeTruthy();
  expect(screen.getByRole('option', { name: '4,096 tokens, about 6 pages, the most it was trained for' })).toBeTruthy();
  expect(screen.getByText(/doesn't say how to format a chat/)).toBeTruthy();
  // What the maker recommends is shown as it is, and can't be changed.
  expect(screen.getByText("1, the maker's advice")).toBeTruthy();
  await userEvent.click(screen.getByRole('switch', { name: 'Advanced settings' }));
  expect(screen.getByText("64, the maker's advice")).toBeTruthy();
  expect(screen.getByRole('slider', { name: 'Top K' })).toHaveProperty('value', '64');
  expect(screen.getByText('0.05')).toBeTruthy(); // Min P, as the engine has it

  // Each setting says what up and down do.
  const about = screen.getByRole('button', { name: 'About Top K' });
  await userEvent.click(about);
  expect(screen.getByText(/more words to choose from/)).toBeTruthy();
  await userEvent.keyboard('{Escape}');
  expect(screen.queryByText(/more words to choose from/)).toBeNull();
  expect(screen.getByText('Model settings')).toBeTruthy();

  fireEvent.change(screen.getByLabelText('Creativity'), { target: { value: '0.3' } });
  await userEvent.click(screen.getByRole('button', { name: "Use the maker's" }));
  expect(screen.getByText('1, varied')).toBeTruthy();
  await userEvent.click(screen.getByRole('button', { name: 'Cancel' }));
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

const FOLDER = { main: false, downloads: false, found: true, free: 200e9 };
const FOLDER_SETTINGS = {
  context: 8192, temperature: 0.7, system_prompt: '', models_dir: null, models_path: 'C:\\models',
  model_folders: ['E:\\gone'], download_dir: null,
  folders: [
    { ...FOLDER, path: 'C:\\models', main: true, downloads: true },
    { ...FOLDER, path: 'E:\\gone', found: false, free: null },
  ],
  unload_after: 30, other_apps: false, compact: false, compact_share: 0.8, compact_tokens: null,
  compact_prompt: '', default_compact_prompt: '',
};

it('adds and removes folders with models, and chooses the one for downloads', async () => {
  RESPONSES['/api/system/settings'] = FOLDER_SETTINGS;
  window.history.pushState({}, '', '/settings');
  render(<App />);
  expect(await screen.findByText(/Not found/)).toBeTruthy();
  await userEvent.type(screen.getByRole('textbox', { name: 'Add a folder' }), 'D:\\models{enter}');
  await waitFor(() => expect(bodies).toContainEqual({ model_folders: ['E:\\gone', 'D:\\models'] }));
  await waitFor(() => expect(requests.filter((url) => url === '/api/models/').length).toBeGreaterThan(1));
  await userEvent.selectOptions(screen.getByRole('combobox', { name: /Put new models in/ }), 'E:\\gone');
  await waitFor(() => expect(bodies).toContainEqual({ download_dir: 'E:\\gone' }));
  await userEvent.click(screen.getByRole('button', { name: 'Stop using E:\\gone' }));
  await waitFor(() => expect(bodies).toContainEqual({ model_folders: [] }));
});

it('says next to the field why a folder cannot be added', async () => {
  RESPONSES['/api/system/settings'] = FOLDER_SETTINGS;
  window.history.pushState({}, '', '/settings');
  render(<App />);
  const field = await screen.findByRole('textbox', { name: 'Add a folder' });
  const usual = fetch;
  vi.stubGlobal('fetch', (url: string, init?: RequestInit) =>
    init?.method === 'PATCH'
      ? Promise.resolve(Response.json({ detail: "D:\\x doesn't exist." }, { status: 422 }))
      : usual(url, init));
  await userEvent.type(field, 'D:\\x');
  await userEvent.click(screen.getByRole('button', { name: 'Add folder' }));
  expect((await screen.findByRole('alert')).textContent).toBe("D:\\x doesn't exist.");
  expect(field).toHaveProperty('value', 'D:\\x');
});

it('shows where each model is on the disk', async () => {
  const twin = { name: 'twin', quant: null, size: 1e9, params: null, fit: 'gpu', gpu_share: 1 };
  RESPONSES['/api/models/'] = [
    { ...twin, id: 'a/b/twin.gguf', path: 'C:\\models\\a\\b\\twin.gguf', folder: 'C:\\models' },
    { ...twin, id: 'folder-0123abcd:/a/b/twin.gguf', path: 'D:\\more\\a\\b\\twin.gguf', folder: 'D:\\more' },
  ];
  window.history.pushState({}, '', '/library');
  render(<App />);
  expect(await screen.findByText('C:\\models\\a\\b\\twin.gguf')).toBeTruthy();
  await userEvent.click(screen.getAllByRole('button', { name: 'Delete twin' })[1]);
  const dialog = within(screen.getByRole('dialog', { name: 'Delete model?' }));
  expect(dialog.getByText(/D:\\more\\a\\b\\twin\.gguf/)).toBeTruthy();
  await userEvent.click(dialog.getByRole('button', { name: 'Cancel' }));
  // In the short list, only models with the same name need it.
  await userEvent.keyboard('{Control>}m{/Control}');
  expect(await screen.findByText(/in D:\\more/)).toBeTruthy();
  RESPONSES['/api/models/'] = [];
});

it('starts the local server, and records and deletes requests only when asked', async () => {
  const settings = { other_apps: false, server_port: 8001, server_log: 'off' };
  const server = { running: false, error: null, current: [], log_path: 'C:\\logs\\local-server.jsonl', log_size: 0 };
  RESPONSES['/api/system/settings'] = settings;
  RESPONSES['/api/server/'] = server;
  RESPONSES['/api/server/log'] = [];
  window.history.pushState({}, '', '/server');
  render(<App />);
  expect(await screen.findByText('Stopped')).toBeTruthy();
  expect(screen.getByText('http://127.0.0.1:8001/v1')).toBeTruthy();
  expect(screen.getByRole('radio', { name: /Don't record/ })).toHaveProperty('checked', true);
  expect(screen.getByRole('button', { name: 'Delete log' })).toHaveProperty('disabled', true);

  RESPONSES['PATCH /api/system/settings'] = { ...settings, other_apps: true };
  RESPONSES['/api/server/'] = {
    ...server, running: true, log_size: 300,
    current: [{ id: 1, app: 'Zed', path: '/v1/chat/completions', model: 'a/b/small.gguf', waiting: true, writing: false, seconds: 3.2 }],
  };
  RESPONSES['/api/server/log'] = [{
    time: 1798689211, seconds: 2.5, app: 'My editor', path: '/v1/chat/completions', model: null, status: 200,
    stopped: false, tokens: 12, error: null, question: 'Why?', answer: 'Because.',
  }];
  await userEvent.click(screen.getByRole('button', { name: 'Start' }));
  expect(bodies.at(-1)).toEqual({ other_apps: true });
  expect(await screen.findByText('Running')).toBeTruthy();
  expect(await screen.findByText('Zed')).toBeTruthy();
  expect(screen.getByText(/Waiting for its turn, 3 s/)).toBeTruthy();
  expect(await screen.findByText('Because.')).toBeTruthy();

  await userEvent.click(screen.getByRole('radio', { name: /Requests only/ }));
  expect(bodies.at(-1)).toEqual({ server_log: 'requests' });

  const port = screen.getByRole('textbox', { name: 'Port' });
  await userEvent.clear(port);
  await userEvent.type(port, '80');
  expect(screen.getByRole('button', { name: 'Change' })).toHaveProperty('disabled', true);
  expect(screen.getByText('Enter a number from 1024 to 65535.')).toBeTruthy();

  await userEvent.click(screen.getByRole('button', { name: 'Delete log' }));
  await userEvent.click(screen.getByRole('button', { name: 'Delete' }));
  await waitFor(() => expect(requests.filter((url) => url === '/api/server/log').length).toBeGreaterThan(1));
  delete RESPONSES['PATCH /api/system/settings'];
});

const CHANGE = {
  id: 3, path: 'accounts.txt', new: false, kept: false, added: 1, removed: 2, cut: false, loses_most: true,
  lines: [
    { kind: 'removed', text: 'rent 700' }, { kind: 'removed', text: 'savings 1200' },
    { kind: 'added', text: 'archived' },
  ],
};

it('shows what a model wants to change, and writes it only when asked to', async () => {
  const chat = { id: 9, title: 'House', created_at: '2026-12-01T00:00:00Z', updated_at: '2026-12-01T00:00:00Z' };
  RESPONSES['/api/chat/'] = [chat];
  RESPONSES['/api/chat/9/messages'] = [
    { id: 1, role: 'user', content: 'Tidy up', extra: null, created_at: chat.created_at },
    {
      id: 2, role: 'assistant', content: 'I tidied up.', created_at: chat.created_at,
      extra: { steps: [{ tool: 'read_file', path: 'accounts.txt', ok: true }, { tool: 'write_file', path: 'accounts.txt', ok: true }] },
    },
  ];
  RESPONSES['/api/chat/9/summaries'] = [];
  RESPONSES['/api/workspaces/9'] = { path: 'C:\\Users\\Alec\\House', waiting: [CHANGE], kept: [] };
  RESPONSES['/api/workspaces/9/changes/3/keep'] = {
    path: 'C:\\Users\\Alec\\House', waiting: [], kept: [{ ...CHANGE, kept: true }],
  };
  window.history.pushState({}, '', '/chat/9');
  render(<App />);
  const review = await screen.findByRole('region', { name: 'Changes to your files' });
  expect(review.textContent).toContain('1 file would change');
  expect(review.textContent).toContain('This removes most of what is in the file.');
  expect(within(review).getByText('savings 1200')).toBeTruthy();
  expect(await screen.findByText('Worked in your files, 2 steps')).toBeTruthy();
  expect(screen.getByRole('button', { name: 'Workspace: House' })).toBeTruthy();
  expect(requests.some((url) => url.includes('/changes/'))).toBe(false);

  await userEvent.click(within(review).getByRole('button', { name: 'Keep accounts.txt' }));
  expect(await screen.findByText('You kept 1 change')).toBeTruthy();
  expect(screen.getByRole('button', { name: 'Undo accounts.txt' })).toBeTruthy();
  RESPONSES['/api/chat/'] = [];
});

it('chooses a workspace for a new chat', async () => {
  RESPONSES['/api/workspaces/choosing'] = { dialog: false };
  RESPONSES['/api/workspaces/allowed'] = { path: 'D:\\Garden' };
  window.history.pushState({}, '', '/');
  render(<App />);
  await userEvent.click(screen.getByRole('button', { name: 'Choose a workspace' }));
  await userEvent.type(screen.getByRole('textbox', { name: 'Folder' }), 'D:/Garden');
  await userEvent.click(screen.getByRole('button', { name: 'Use this folder' }));
  expect(await screen.findByRole('button', { name: 'Workspace: Garden' })).toBeTruthy();
});

it('loads the model of a chat again when another app replaced it', async () => {
  const chat = { id: 12, title: 'Mine', pinned: false, folder_id: null, model: LOCAL[1].id, system_prompt: null, created_at: '', updated_at: '2026-12-01T00:00:00Z' };
  const engine = RESPONSES['/api/system/engine'];
  RESPONSES['/api/system/engine'] = { status: 'ready', model: LOCAL[0].id, context: 4096, installed: true };
  RESPONSES['/api/models/'] = LOCAL;
  RESPONSES['/api/models/load'] = { status: 'ready', model: LOCAL[1].id };
  RESPONSES['/api/chat/'] = [chat];
  RESPONSES['/api/chat/12/messages'] = [];
  RESPONSES['/api/chat/12/summaries'] = [];
  RESPONSES['/api/chat/12/reply'] = { type: 'done', message: null };
  window.history.pushState({}, '', '/chat/12');
  render(<App />);
  const picker = await screen.findByRole('button', { name: 'second-4B' });
  await userEvent.click(picker);
  expect(screen.getByText('second-4B loads when you send a message.')).toBeTruthy();
  await userEvent.keyboard('{Escape}');
  await userEvent.type(screen.getByRole('textbox', { name: 'Message' }), 'Hi{enter}');
  await waitFor(() => expect(requests).toContain('/api/chat/12/reply'));
  expect(bodies).toContainEqual({ model: LOCAL[1].id, force: false });

  // Choosing a model in a chat keeps it for that chat.
  await userEvent.click(screen.getByRole('button', { name: 'second-4B' }));
  await userEvent.click(screen.getByRole('button', { name: /first-1B.*GB/ }));
  await waitFor(() => expect(bodies).toContainEqual({ model: LOCAL[0].id }));
  RESPONSES['/api/system/engine'] = engine;
  RESPONSES['/api/models/'] = RESPONSES['/api/chat/'] = [];
  localStorage.clear();
});

it('says what uses the graphics card and who waits, and can stop it', async () => {
  const engine = RESPONSES['/api/system/engine'];
  RESPONSES['/api/system/engine'] = {
    status: 'idle', model: null, installed: true, waiting: [],
    card: { kind: 'job', label: 'Making a picture', model: null, can_stop: true },
  };
  window.history.pushState({}, '', '/');
  render(<App />);
  expect(await screen.findByText('Making a picture.')).toBeTruthy();
  await userEvent.click(screen.getByRole('button', { name: 'Stop it' }));
  expect(requests).toContain('/api/system/card/stop');
  RESPONSES['/api/system/engine'] = {
    status: 'ready', model: 'a/mine.gguf', installed: true, card: null,
    waiting: [{ kind: 'app', label: 'Another app', model: 'a/theirs.gguf' }],
  };
  expect(await screen.findByText(/Another app is waiting for theirs/)).toBeTruthy();
  RESPONSES['/api/system/engine'] = engine;
});

it('downloads the helper that guesses ahead, and compares the speed', async () => {
  const id = 'a/b/m.gguf';
  const file = { repo_id: 'a/b', variant: 'mtp-m.gguf' };
  RESPONSES['/api/models/'] = [{ id, name: 'm', quant: null, size: 4e9, params: null, fit: 'gpu', gpu_share: 1 }];
  const info = {
    chosen: { context: null, gpu_layers: null, small_cache: null, pictures: null, expert_cache: null, gpu_free: null, guess_ahead: null, temperature: null, thinking: null, max_tokens: null, top_p: null, top_k: null, min_p: null, repeat_penalty: null, seed: null, stop: null },
    defaults: { context: 8192, temperature: 0.7, top_p: 0.95 }, warning: null, layers: 32, max_context: 8192,
    estimate: { fit: 'gpu', gpu_memory: 4 * GIB, ram_memory: 0, gpu_share: 1 }, guesser: null, engine_guesses: true,
  };
  RESPONSES['/api/models/settings'] = info;
  RESPONSES['/api/models/settings/preview'] = { ...info, guesser: 'file' };
  RESPONSES['/api/models/settings/helper'] = { ...file, size: 5e8 };
  RESPONSES['/api/models/settings/test'] = {
    new: { speed: 20, guesses: true, error: null }, saved: { speed: 40, guesses: false, error: null },
  };
  window.history.pushState({}, '', '/library');
  render(<App />);
  await userEvent.click(await screen.findByRole('button', { name: 'Settings for m' }));
  expect(await screen.findByText('Needs an extra file for this model, 500 MB.')).toBeTruthy();
  const guess = () => screen.getByRole('switch', { name: 'Guess ahead to write faster' });
  expect(guess()).toHaveProperty('disabled', true);
  const before = RESPONSES['/api/hub/downloads'];
  RESPONSES['/api/hub/downloads'] = [{ ...file, id: '1', status: 'done', error: null, received: 5e8, total: 5e8, speed: 0 }];
  await userEvent.click(screen.getByRole('button', { name: 'Download' }));
  expect(bodies).toContainEqual({ ...file, model: id });
  await waitFor(() => expect(guess()).toHaveProperty('disabled', false));
  await userEvent.click(guess());
  await userEvent.click(screen.getByRole('button', { name: 'Test speed' }));
  expect(await screen.findByText('15 words a second')).toBeTruthy();
  expect(screen.getByText('30 words a second')).toBeTruthy();
  // The numbers are for these settings only.
  await userEvent.click(guess());
  expect(screen.queryByText('15 words a second')).toBeNull();
  RESPONSES['/api/hub/downloads'] = before;
  RESPONSES['/api/models/'] = [];
});
