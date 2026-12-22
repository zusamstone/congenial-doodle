import { cleanup, render, screen, waitFor } from '@testing-library/react';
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
      { ...HUB_MODEL, id: 'acme/small', name: 'small', fit: 'gpu' },
      { ...HUB_MODEL, id: 'acme/huge', name: 'huge', fit: 'too_big' },
    ],
    next_cursor: null,
  },
};
const requests: string[] = [];

beforeEach(() => {
  requests.length = 0;
  vi.stubGlobal('matchMedia', () => ({ matches: false }));
  Element.prototype.scrollTo = () => undefined;
  vi.stubGlobal('fetch', (url: string) => {
    requests.push(url);
    return Promise.resolve(Response.json(RESPONSES[url.split('?')[0]] ?? {}));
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

it('recommends sizes, hides models that are too big, and sorts', async () => {
  window.history.pushState({}, '', '/discover');
  render(<App />);
  await screen.findByText('small');
  expect(await screen.findByText(/RTX 4060, 8 GB and 16 GB of memory/)).toBeTruthy();
  expect(screen.queryByText('huge')).toBeNull();

  await userEvent.click(screen.getByRole('checkbox', { name: /fit this PC/ }));
  expect(screen.getByText('huge')).toBeTruthy();

  await userEvent.selectOptions(screen.getByRole('combobox'), 'downloads');
  await waitFor(() => expect(requests.some((url) => url.includes('sort=downloads'))).toBe(true));
});
