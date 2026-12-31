import { cleanup, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, expect, it, vi } from 'vitest';
import { AppContext, type AppState } from '@/state/app';
import type { BuiltInImagesState, Download, ImageModel, ImageSettings } from '@/types';
import { api } from '@/utils/api';
import { BuiltInImages } from './BuiltInImages';
import { ImageAppSettings } from './ImageAppSettings';

const GB = 1024 ** 3;
const klein: ImageModel = {
  id: 'klein', name: 'FLUX.2 klein 4B', about: 'Fast.', license: 'Apache 2.0', page: 'https://example.com',
  size: 5e9, to_download: 5e9, downloaded: false, own: false, problem: null, fit: 'gpu', gpu_memory: 3 * GB, ram_memory: 0,
};
const old: ImageModel = { ...klein, id: 'old', name: 'Old', downloaded: true, to_download: 0, fit: 'cpu', ram_memory: 4 * GB };
const broken: ImageModel = { ...old, id: 'own:x', name: 'x', own: true, page: null, problem: 'This file is damaged.' };
const state = (models: ImageModel[], chosen: string | null = null): BuiltInImagesState => ({
  engine: { status: 'idle', error: null, received: 0, total: 0, installed: true, backend: 'CUDA' },
  models, recommended: 'klein', chosen, folder: 'C:\\models\\Image models\\added',
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

function show(found: BuiltInImagesState, downloads: Partial<Download>[] = []) {
  vi.spyOn(api, 'get').mockResolvedValue(found);
  const change = vi.fn().mockResolvedValue(undefined);
  const refreshDownloads = vi.fn().mockResolvedValue(undefined);
  render(
    <AppContext value={{ downloads, refreshDownloads } as unknown as AppState}>
      <BuiltInImages busy={false} change={change} onModels={vi.fn().mockResolvedValue(undefined)} />
    </AppContext>,
  );
  return { change, refreshDownloads };
}

it('recommends a model and downloads it', async () => {
  const post = vi.spyOn(api, 'post').mockResolvedValue({});
  const { refreshDownloads } = show(state([klein]));
  const row = await screen.findByRole('listitem', { name: 'FLUX.2 klein 4B' });
  within(row).getByText('Recommended for this PC');
  within(row).getByText(/up to about 3 GB of graphics memory/);
  screen.getByText(/runs on the graphics card, with CUDA/);
  await userEvent.click(within(row).getByRole('button', { name: 'Download FLUX.2 klein 4B' }));
  expect(post).toHaveBeenCalledWith('/hub/downloads', { repo_id: 'image-model', variant: 'FLUX.2 klein 4B' });
  await waitFor(() => expect(refreshDownloads).toHaveBeenCalled());
});

it('shows how far a download is in place of the button', async () => {
  show(state([klein]), [
    { id: 'd', repo_id: 'image-model', variant: 'FLUX.2 klein 4B', status: 'downloading', received: 1, total: 2, speed: 0, error: null },
  ]);
  const row = await screen.findByRole('listitem', { name: 'FLUX.2 klein 4B' });
  within(row).getByRole('progressbar');
  expect(within(row).queryByRole('button', { name: /^Download/ })).toBeNull();
});

it('changes the model without the numbers of the one before', async () => {
  const { change } = show(state([{ ...klein, downloaded: true }, old, broken], 'klein'));
  within(await screen.findByRole('listitem', { name: 'FLUX.2 klein 4B' })).getByText('Makes your pictures');
  const row = screen.getByRole('listitem', { name: 'Old' });
  within(row).getByText('Slow, on processor');
  await userEvent.click(within(row).getByRole('button', { name: 'Use Old' }));
  expect(change).toHaveBeenCalledWith({ built_in_model: 'old', width: null, height: null, steps: null, guidance: null });
  const damaged = screen.getByRole('listitem', { name: 'x' });
  within(damaged).getByText('This file is damaged.');
  expect(within(damaged).queryByRole('button')).toBeNull();
});

it('lets the person choose between the built-in generator and an image app', async () => {
  vi.spyOn(api, 'get').mockImplementation(async (path) =>
    (path === '/images/built-in' ? state([klein]) : path === '/images/choices'
      ? { kinds: {}, defaults: {}, styles: [], style: '' }
      : { connected: false, built_in: true, problem: null, models: [], reads: null }) as never);
  const save = vi.fn().mockResolvedValue(true);
  const images = { source: null, built_in_model: '', url: null, model: '', kinds: {}, wordings: {}, styles: null, style: '' } as unknown as ImageSettings;
  render(
    <AppContext value={{ downloads: [] } as unknown as AppState}>
      <ImageAppSettings images={images} save={save} />
    </AppContext>,
  );
  await screen.findByRole('listitem', { name: 'FLUX.2 klein 4B' });
  expect(screen.queryByLabelText('Address of the image app')).toBeNull();
  await userEvent.click(screen.getByRole('radio', { name: /An image app that you run/ }));
  expect(save).toHaveBeenCalledWith(expect.objectContaining({ source: 'app', steps: null }));
});
