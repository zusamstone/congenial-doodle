import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, expect, it, vi } from 'vitest';
import { AppContext, type AppState } from '@/state/app';
import type { OutsideEngine, Settings } from '@/types';
import { EngineSettings } from './EngineSettings';

const engine = (name: string, more: Partial<OutsideEngine> = {}): OutsideEngine => ({
  name, address: 'http://127.0.0.1:8080', frees: false, measures: false,
  takes: ['temperature'], ignores: ['context', 'top_k'], ...more,
});

const settings = (chosen: Settings['outside_engine']) => ({
  outside_engine: chosen,
  outside_address: '',
  outside_engines: {
    ollama: engine('Ollama', { frees: true, measures: true, ignores: [] }),
    lm_studio: engine('LM Studio'), strata: engine('Strata'), basalt: engine('Basalt'),
    basalt_ada: engine('Basalt-Ada'), other: engine('the other engine'),
  },
}) as unknown as Settings;

function show(chosen: Settings['outside_engine'], save = vi.fn(() => Promise.resolve(true))) {
  const app = { hardware: { gpus: [{ name: 'NVIDIA GeForce RTX 4060 Laptop GPU', vendor: 'NVIDIA', vram_total: 8e9 }] } };
  vi.stubGlobal('fetch', vi.fn(() => Promise.resolve(new Response(JSON.stringify({ found: true, models: ['a', 'b'], problem: null })))));
  render(
    <AppContext value={app as unknown as AppState}>
      <EngineSettings settings={settings(chosen)} save={save} />
    </AppContext>,
  );
  return save;
}

afterEach(() => vi.unstubAllGlobals());

it('explains each engine and says which suit the graphics card', async () => {
  const stop = vi.fn();
  document.addEventListener('keydown', (event) => !event.defaultPrevented && stop());
  const save = show(null);
  expect(screen.getByRole<HTMLInputElement>('radio', { name: /Built in/ }).checked).toBe(true);
  expect(screen.getByText('Not for your card')).toBeTruthy();
  expect(screen.getByText('Works with your card')).toBeTruthy();
  const about = screen.getByRole('button', { name: 'About Basalt-Ada' });
  await userEvent.click(about);
  expect(screen.getByText(/by one developer/)).toBeTruthy();
  expect(save).not.toHaveBeenCalled();
  // Escape closes the text, and doesn't also stop a reply.
  await userEvent.keyboard('{Escape}');
  expect(screen.queryByText(/by one developer/)).toBeNull();
  expect(stop).not.toHaveBeenCalled();
  await userEvent.click(screen.getByRole('radio', { name: /Ollama/ }));
  expect(save).toHaveBeenCalledWith({ outside_engine: 'ollama', outside_address: '' });
});

it('says what an engine ignores and whether it was found', async () => {
  show('basalt');
  expect(await screen.findByText(/Found Basalt, with 2 models/)).toBeTruthy();
  expect(screen.getByText(/It ignores these: conversation length, Top K\./)).toBeTruthy();
  expect(screen.getByText(/can't make it unload a model/)).toBeTruthy();
});

it('says that Ollama obeys everything', async () => {
  show('ollama');
  expect(await screen.findByText(/It obeys every setting/)).toBeTruthy();
  expect(screen.getByText(/can ask it to unload a model/)).toBeTruthy();
});
