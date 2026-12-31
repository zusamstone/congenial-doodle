import { cleanup, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, expect, it, vi } from 'vitest';
import { AppContext, type AppState } from '@/state/app';
import type { ImageAppState, Message } from '@/types';
import { api } from '@/utils/api';
import { Composer } from './Composer';
import { MessageView } from './MessageView';

const comfy: ImageAppState = {
  connected: true, name: 'ComfyUI', problem: null, note: null, models: [], takes_workflows: true,
  has_workflow: false, recipe: null,
};
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

function compose(state: ImageAppState) {
  vi.spyOn(api, 'get').mockResolvedValue(state);
  const onSend = vi.fn();
  render(
    <AppContext value={{ engine: null } as unknown as AppState}>
      <MemoryRouter>
        <Composer running={false} model={null} onSend={onSend} onStop={vi.fn()} />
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
  await userEvent.click(send);
  expect(onSend).toHaveBeenCalledWith('A fox', [], true);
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
    id: 5, role: 'assistant', content: 'A fox', extra: { made_with: 'ComfyUI', files: [{ name: 'picture.png' }] },
  } as unknown as Message;
  render(
    <MessageView
      message={message} chatId={1} busy={false} onEdit={onEdit} onRegenerate={vi.fn()} onBranch={vi.fn()} onVersion={vi.fn()}
    />,
  );
  expect(screen.getByRole('img', { name: 'A fox' }).getAttribute('src')).toBe('/api/chat/1/messages/5/pictures/0?v=0');
  screen.getByText('Made with ComfyUI');
  await userEvent.click(screen.getByRole('button', { name: 'Edit the description' }));
  await userEvent.type(screen.getByRole('textbox', { name: 'Edit message' }), ' at night');
  await userEvent.click(screen.getByRole('button', { name: 'Make it' }));
  expect(onEdit).toHaveBeenCalledWith('A fox at night');
});
