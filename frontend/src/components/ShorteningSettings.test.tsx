import { fireEvent, render, screen } from '@testing-library/react';
import { expect, it, vi } from 'vitest';
import { ShorteningSettings } from './ShorteningSettings';
import type { Settings } from '@/types';

it('says next to the field that a number of tokens is too low', () => {
  const save = vi.fn(async () => undefined);
  const settings = {
    compact: true, compact_share: 0.8, compact_tokens: 1500, compact_prompt: '',
    default_compact_prompt: 'Sum up.', context: 8192,
  } as Settings;
  render(<ShorteningSettings settings={settings} save={save} />);
  const field = screen.getByRole('spinbutton', { name: 'Number of tokens' });
  fireEvent.change(field, { target: { value: '100' } });
  fireEvent.blur(field);
  expect(screen.getByRole('alert').textContent).toContain('from 512');
  expect(save).not.toHaveBeenCalled();
  fireEvent.change(field, { target: { value: '2000' } });
  fireEvent.blur(field);
  expect(screen.queryByRole('alert')).toBeNull();
  expect(save).toHaveBeenCalledWith({ compact_tokens: 2000 });
});
