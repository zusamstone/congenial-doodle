export const MODES = ['system', 'light', 'dark'] as const;
export const SCHEMES = ['mint', 'clay', 'graphite', 'sepia', 'contrast'] as const;
export const SIZES = ['small', 'normal', 'large', 'larger'] as const;

export interface Appearance {
  mode: (typeof MODES)[number];
  scheme: (typeof SCHEMES)[number];
  /** Of the text in chats. */
  size: (typeof SIZES)[number];
  font: 'sans' | 'serif';
  /** 'system' follows Windows. */
  motion: 'system' | 'less';
}

const PIXELS: Record<Appearance['size'], number> = { small: 14, normal: 16, large: 18, larger: 21 };

function stored<T extends string>(key: string, known: readonly T[]): T {
  const value = localStorage.getItem(key);
  return known.find((one) => one === value) ?? known[0];
}

export function readAppearance(): Appearance {
  return {
    mode: stored('theme', MODES),
    scheme: stored('scheme', SCHEMES),
    size: localStorage.getItem('size') === null ? 'normal' : stored('size', SIZES),
    font: stored('font', ['sans', 'serif']),
    motion: stored('motion', ['system', 'less']),
  };
}

const systemIsDark = () => window.matchMedia('(prefers-color-scheme: dark)').matches;
export const isDark = (mode: Appearance['mode']) =>
  mode === 'dark' || (mode === 'system' && systemIsDark());

// index.html sets the colors by the same rule, so the right ones show before the app loads.
export function showAppearance(look: Appearance): void {
  const root = document.documentElement;
  root.classList.toggle('dark', isDark(look.mode));
  root.dataset.scheme = look.scheme;
  root.dataset.font = look.font;
  root.dataset.motion = look.motion;
  root.style.setProperty('--reading-size', `${PIXELS[look.size] / 16}rem`);
}

export function saveAppearance(look: Appearance): void {
  localStorage.setItem('theme', look.mode);
  for (const key of ['scheme', 'size', 'font', 'motion'] as const) localStorage.setItem(key, look[key]);
  showAppearance(look);
}

/** Windows can switch between light and dark while the app is open, such as at sunset. */
export function followSystem(): void {
  window
    .matchMedia('(prefers-color-scheme: dark)')
    .addEventListener('change', () => showAppearance(readAppearance()));
}
