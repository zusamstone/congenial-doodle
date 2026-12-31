import { expect, test } from 'vitest';
import { render, screen } from '@testing-library/react';
import { FitBadge } from './FitBadge';

test('a split model says how much is on the graphics card', () => {
  render(<FitBadge model={{ fit: 'partial', gpu_share: 0.62 }} />);
  expect(screen.getByText('Slower, 62% on GPU')).toBeTruthy();
});

test('a model whose experts wait in memory is not called a slow split', () => {
  render(<FitBadge model={{ fit: 'partial', gpu_share: 0.27, experts_in_ram: true }} />);
  const badge = screen.getByText('Fits, shared with memory');
  expect(badge.title).toContain('experts');
  expect(screen.queryByText(/27%/)).toBeNull();
});

test('experts in memory do not hide a model that is too big', () => {
  render(<FitBadge model={{ fit: 'too_big', gpu_share: 0.2, experts_in_ram: true }} />);
  expect(screen.getByText('Too big')).toBeTruthy();
});
