import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import { expect, it, vi } from 'vitest';
import { AppContext, type AppState } from '@/state/app';
import { Layout } from './Layout';

it('closes the model menu with Escape without stopping the reply', async () => {
  const stop = vi.fn();
  const app = { stop, chats: [], models: [], messages: {}, summaries: {}, engine: null, live: null, modelOf: () => null };
  render(
    <AppContext value={app as unknown as AppState}>
      <MemoryRouter>
        <Layout />
      </MemoryRouter>
    </AppContext>,
  );
  const picker = screen.getByRole('button', { name: 'Choose a model' });
  await userEvent.click(picker);
  await userEvent.keyboard('{Escape}');
  expect(picker.getAttribute('aria-expanded')).toBe('false');
  expect(stop).not.toHaveBeenCalled();
  await userEvent.keyboard('{Escape}');
  expect(stop).toHaveBeenCalledOnce();
});
