import { describe, expect, it } from 'vitest';
import type { ReplyEvent } from '@/types';
import { encodePath, readEvents } from './api';
import { describeMemory, formatAgo, formatMemory, formatParams, formatSize, groupByAge, modelName } from './format';
import { markMath } from './math';

describe('formatting', () => {
  it('shows sizes the way people know them', () => {
    expect(formatSize(4_920_000_000)).toBe('4.9 GB');
    expect(formatSize(105_000_000)).toBe('105 MB');
    expect(formatMemory(16376 * 1024 ** 2)).toBe('16 GB');
    expect(formatParams(8e9)).toBe('8B');
    expect(formatParams(1.5e9)).toBe('1.5B');
    expect(formatParams(270e6)).toBe('270M');
  });

  it('shortens model ids', () => {
    expect(modelName('acme/m-GGUF/m-Q8_0-00001-of-00002.gguf')).toBe('m-Q8_0');
    expect(encodePath('acme/a b.gguf')).toBe('acme/a%20b.gguf');
  });

  it('says how long ago', () => {
    const now = Date.parse('2026-12-22T00:00:00Z');
    expect(formatAgo('2026-12-21T22:00:00Z', now)).toBe('today');
    expect(formatAgo('2026-12-10T00:00:00Z', now)).toBe('12 days ago');
    expect(formatAgo('2025-12-01T00:00:00Z', now)).toBe('1 year ago');
  });

  it('groups chats by age, with pinned ones first', () => {
    const now = new Date(2026, 11, 22, 12);
    const chat = (days: number, pinned = false) => ({
      pinned,
      updated_at: new Date(2026, 11, 22 - days, 9).toISOString(),
    });
    const groups = groupByAge([chat(0), chat(1), chat(3), chat(40), chat(40, true)], now);
    expect(groups.map((group) => group.label)).toEqual([
      'Pinned',
      'Today',
      'Yesterday',
      'Previous 7 days',
      'Older',
    ]);
  });
});

describe('readEvents', () => {
  it('joins events and characters that were split between chunks', async () => {
    const bytes = new TextEncoder().encode(
      '{"type":"text","text":"héllo"}\n{"type":"done","message":null}\n',
    );
    const body = new ReadableStream<Uint8Array>({
      start(controller) {
        for (const byte of bytes) controller.enqueue(new Uint8Array([byte]));
        controller.close();
      },
    });
    const events: ReplyEvent[] = [];
    for await (const event of readEvents(body)) events.push(event);
    expect(events).toEqual([
      { type: 'text', text: 'héllo' },
      { type: 'done', message: null },
    ]);
  });
});

it('says where a model goes in memory', () => {
  const gib = 1024 ** 3;
  expect(describeMemory(7 * gib, 5.24 * gib)).toBe('7 GB graphics + 5.2 GB system memory');
  expect(describeMemory(0, 0.02 * gib)).toBe('0.1 GB system memory');
});

it('finds formulas, but leaves money and code alone', () => {
  expect(markMath('So \\(a+b\\) and $x^2$ and $n$.')).toBe('So $$a+b$$ and $$x^2$$ and $$n$$.');
  expect(markMath('\\[\\frac{1}{2}\\]').trim()).toBe('$$\n\\frac{1}{2}\n$$');
  for (const same of ['It costs $5, or $10 for two.', '`$x^2$`', '```sh\necho $a=$b\n```', '$$y$$']) {
    expect(markMath(same)).toBe(same);
  }
});
