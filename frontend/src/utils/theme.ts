export type Theme = 'system' | 'light' | 'dark';

const systemIsDark = () => window.matchMedia('(prefers-color-scheme: dark)').matches;

export function readTheme(): Theme {
  const stored = localStorage.getItem('theme');
  return stored === 'light' || stored === 'dark' ? stored : 'system';
}

// index.html repeats this rule, so the right theme shows before the app loads.
export function applyTheme(theme: Theme): void {
  localStorage.setItem('theme', theme);
  const dark = theme === 'dark' || (theme === 'system' && systemIsDark());
  document.documentElement.classList.toggle('dark', dark);
}
