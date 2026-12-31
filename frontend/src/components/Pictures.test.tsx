import { cleanup, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, expect, it, vi } from 'vitest';
import { AppContext, type AppState } from '@/state/app';
import type { ImageAppState, ImageSettings, Message } from '@/types';
import { api } from '@/utils/api';
import { Composer } from './Composer';
import { ImageNumbers } from './ImageNumbers';
import { ImageStyles } from './ImageStyles';
import { ImageWording } from './ImageWording';
import { MessageView } from './MessageView';

const comfy: ImageAppState = {
  connected: true, name: 'ComfyUI', problem: null, note: null, models: [], takes_workflows: true,
  has_workflow: false, recipe: null, reads: null, recommended: null, family: null, source: null,
  by_maker: false, samplers: [], schedulers: [], differences: [], lost: [], separate: [],
};
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

function compose(state: ImageAppState) {
  const choices = {
    kinds: {}, defaults: {}, style: 'photo',
    styles: [{ id: 'photo', name: 'Photo', words: 'photo' }, { id: 'ink', name: 'Ink', words: 'ink' }],
  };
  vi.spyOn(api, 'get').mockImplementation(async (path) => (path === '/images/choices' ? choices : state) as never);
  const onSend = vi.fn();
  render(
    <AppContext value={{ engine: null } as unknown as AppState}>
      <MemoryRouter>
        <Composer running={false} model={null} onSend={onSend} onStop={vi.fn()} onWorkspace={vi.fn()} />
      </MemoryRouter>
    </AppContext>,
  );
  return onSend;
}

it('asks for a picture when the picture button is on', async () => {
  const onSend = compose(comfy);
  await userEvent.click(screen.getByRole('button', { name: 'Make a picture' }));
  await userEvent.type(screen.getByRole('textbox', { name: 'Message' }), 'A fox');
  const send = screen.getByRole('button', { name: 'Send' }) as HTMLButtonElement;
  await waitFor(() => expect(send.disabled).toBe(false));
  const style = await screen.findByRole('combobox', { name: 'Style' });
  expect((style as HTMLSelectElement).value).toBe('photo');
  await userEvent.selectOptions(style, 'Ink');
  await userEvent.click(send);
  expect(onSend).toHaveBeenCalledWith('A fox', [], true, 'ink');
});

it('says what to do when the image app is closed, and keeps the message', async () => {
  const onSend = compose({ ...comfy, connected: false, problem: 'ComfyUI is not open.' });
  await userEvent.click(screen.getByRole('button', { name: 'Make a picture' }));
  await userEvent.type(screen.getByRole('textbox', { name: 'Message' }), 'A fox{Enter}');
  await screen.findByText('ComfyUI is not open.');
  expect(screen.getByRole('link', { name: 'Picture settings' }).getAttribute('href')).toBe('/settings#pictures');
  expect(onSend).not.toHaveBeenCalled();
});

it('makes a picture again from an edited description', async () => {
  const onEdit = vi.fn();
  const message = {
    id: 5, role: 'assistant', content: 'A fox', extra: { made_with: 'ComfyUI', style: { id: 'ink', name: 'Ink' }, files: [{ name: 'picture.png' }] },
  } as unknown as Message;
  render(
    <MessageView
      message={message} chatId={1} busy={false} onEdit={onEdit} onRegenerate={vi.fn()} onBranch={vi.fn()} onVersion={vi.fn()}
    />,
  );
  expect(screen.getByRole('img', { name: 'A fox' }).getAttribute('src')).toBe('/api/chat/1/messages/5/pictures/0?v=0');
  screen.getByText('Made with ComfyUI, Ink');
  await userEvent.click(screen.getByRole('button', { name: 'Edit the description' }));
  await userEvent.type(screen.getByRole('textbox', { name: 'Edit message' }), ' at night');
  await userEvent.click(screen.getByRole('button', { name: 'Make it' }));
  expect(onEdit).toHaveBeenCalledWith('A fox at night');
});

const images = { kinds: {}, wordings: {}, styles: null, style: '' } as unknown as ImageSettings;

it('lets a person say what a model understands, and change its instruction', async () => {
  const pony = { instruction: 'Write tags.', before: 'score_9', avoid: '' };
  vi.spyOn(api, 'get').mockResolvedValue({ kinds: { sdxl: pony }, defaults: {}, styles: [], style: '' });
  const change = vi.fn().mockResolvedValue(undefined);
  render(<ImageWording reads={{ model: 'mix', kind: 'sdxl', sure: false }} images={images} busy={false} change={change} />);
  screen.getByText(/can't tell for mix/);
  await userEvent.selectOptions(screen.getByRole('combobox'), 'pony');
  expect(change).toHaveBeenCalledWith({ kinds: { mix: 'pony' } });
  await userEvent.type(await screen.findByDisplayValue('Write tags.'), ' Rhyme.');
  await userEvent.tab();
  expect(change).toHaveBeenLastCalledWith({ wordings: { sdxl: { instruction: 'Write tags. Rhyme.' } } });
});

it('adds, and deletes styles', async () => {
  const photo = { id: 'photo', name: 'Photo', words: 'photo', sentence: '', avoid: '' };
  vi.spyOn(api, 'get').mockResolvedValue({ kinds: {}, defaults: {}, styles: [photo], style: 'photo' });
  const change = vi.fn().mockResolvedValue(undefined);
  render(<ImageStyles images={{ ...images, style: 'photo' }} change={change} />);
  await userEvent.click(await screen.findByRole('button', { name: 'New style', hidden: true }));
  await userEvent.type(screen.getByLabelText('Name'), 'Ink');
  await userEvent.type(screen.getByLabelText('Key words'), 'ink');
  await userEvent.click(screen.getByRole('button', { name: 'Save style', hidden: true }));
  const { styles } = change.mock.calls[0][0] as { styles: unknown[] };
  expect(styles).toEqual([photo, expect.objectContaining({ name: 'Ink', words: 'ink', avoid: '' })]);
  await userEvent.click(screen.getByRole('button', { name: 'Delete Photo', hidden: true }));
  expect(change).toHaveBeenLastCalledWith({ styles: [], style: '' });
});

it('shows what is recommended, and keeps a choice for this model only', async () => {
  const recommended = {
    width: 1024, height: 1024, steps: 25, guidance: 7, sampler: 'dpmpp_2m', scheduler: 'karras',
  };
  const change = vi.fn(async () => undefined);
  const images = { numbers: { m: { steps: 40 }, other: { steps: 3 } } } as unknown as ImageSettings;
  render(
    <ImageNumbers
      app={{
        ...comfy, recommended, recipe: { ...recommended, steps: 40 }, family: 'SDXL', source: 'https://x.test',
        samplers: ['euler', 'dpmpp_2m'], schedulers: ['karras'], reads: { model: 'm', kind: 'sdxl', sure: true },
      }}
      images={images}
      busy={false}
      change={change}
    />,
  );
  expect(screen.getByText('Recommended: 25')).toBeTruthy();
  await userEvent.selectOptions(screen.getByRole('combobox', { name: /Sampler/ }), 'euler');
  expect(change).toHaveBeenLastCalledWith({
    numbers: { m: { steps: 40, sampler: 'euler' }, other: { steps: 3 } },
  });
  await userEvent.click(screen.getByRole('button', { name: 'Use what is recommended' }));
  expect(change).toHaveBeenLastCalledWith({ numbers: { other: { steps: 3 } } });
});
