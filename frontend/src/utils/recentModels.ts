const RECENT = 'recent-models';

/** The ids of the models that were used lately, newest first. */
export function recentModels(): string[] {
  try {
    const stored: unknown = JSON.parse(localStorage.getItem(RECENT) ?? '[]');
    return Array.isArray(stored) ? stored.filter((id) => typeof id === 'string') : [];
  } catch {
    return [];
  }
}

export function rememberModel(id: string): void {
  const ids = [id, ...recentModels().filter((other) => other !== id)].slice(0, 20);
  localStorage.setItem(RECENT, JSON.stringify(ids));
}

/** Models that were used lately come first. The others keep their order. */
export function recentFirst<T extends { id: string }>(models: T[]): T[] {
  const place = new Map(recentModels().map((id, index) => [id, index]));
  const of = (model: T) => place.get(model.id) ?? place.size;
  return [...models].sort((a, b) => of(a) - of(b));
}
