import { expect, it } from 'vitest';
import { SCHEMES } from '@/utils/appearance';
import css from './themes.css?raw';

type Color = [number, number, number];

const parse = (hex: string): Color => {
  if (!/^#[0-9a-f]{6}$/.test(hex)) throw new Error(`Not a color: ${hex}`);
  return [1, 3, 5].map((at) => parseInt(hex.slice(at, at + 2), 16)) as Color;
};
const mix = (a: Color, b: Color, share: number) =>
  a.map((value, i) => value * share + b[i] * (1 - share)) as Color;

function luminance(color: Color): number {
  const [r, g, b] = color.map((value) => {
    const c = value / 255;
    return c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
  });
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
}

/** From 1 to 21, as WCAG defines it. Normal text needs 4.5. */
function contrast(a: Color, b: Color): number {
  const [light, dark] = [luminance(a), luminance(b)].sort((x, y) => y - x);
  return (light + 0.05) / (dark + 0.05);
}

/** The hex colors set by the rule with exactly this selector. */
function rule(selector: string): Record<string, string> {
  const body = css.split(`\n${selector} {`)[1]?.split('}')[0];
  if (!body) throw new Error(`No rule for ${selector}`);
  return Object.fromEntries([...body.matchAll(/--([\w-]+): (#\w+);/g)].map((m) => [m[1], m[2]]));
}

const cases = SCHEMES.flatMap((scheme) => [
  { scheme, version: 'light', selectors: ['[data-scheme]', `[data-scheme='${scheme}']`], tint: 0.1 },
  { scheme, version: 'dark', selectors: ['.dark[data-scheme]', `.dark[data-scheme='${scheme}']`], tint: 0.14 },
]);

it.each(cases)('can be read: $scheme, $version', ({ scheme, selectors, tint }) => {
  const hex = Object.assign({}, ...selectors.map(rule)) as Record<string, string>;
  const color = (name: string) => parse(hex[name]);
  const enough = scheme === 'contrast' ? 7 : 4.5;
  const weak: string[] = [];
  const check = (text: string, name: string, background: Color) => {
    const ratio = contrast(color(text), background);
    if (ratio < enough) weak.push(`${text} on ${name}: ${ratio.toFixed(2)}`);
  };

  for (const place of ['bg', 'panel', 'raised', 'hover']) {
    for (const text of ['text', 'muted']) check(text, place, color(place));
  }
  for (const place of ['bg', 'panel', 'raised']) {
    for (const text of ['accent', 'good', 'warn', 'bad']) check(text, place, color(place));
  }
  // Labels have a light tint of their own color behind them, also on a chosen row.
  for (const text of ['good', 'warn', 'bad']) {
    for (const place of ['bg', 'raised', 'hover']) {
      check(text, `its label on ${place}`, mix(color(text), color(place), 0.12));
    }
  }
  check('on-accent', 'accent', color('accent'));
  check('bg', 'bad', color('bad'));
  check('text', 'bubble', mix(color('accent'), color('bg'), tint));
  for (const text of Object.keys(hex).filter((name) => name.startsWith('code-'))) {
    check(text, 'panel', color('panel'));
  }
  expect(weak).toEqual([]);
});
