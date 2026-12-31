export function formatSize(bytes: number): string {
  if (bytes >= 1e9) return `${(bytes / 1e9).toFixed(bytes >= 1e11 ? 0 : 1)} GB`;
  return `${Math.max(1, Math.round(bytes / 1e6))} MB`;
}

/** For small files, such as a log. */
export const formatFileSize = (bytes: number) =>
  bytes < 1e6 ? `${Math.max(1, Math.round(bytes / 1000))} KB` : `${(bytes / 1e6).toFixed(1)} MB`;

/** Memory is sold in binary units, so 8 GiB is shown as 8 GB. */
export const formatMemory = (bytes: number) => `${Math.round(bytes / 1024 ** 3)} GB`;

/** Say where a model's memory goes, such as "7 GB graphics + 5 GB system memory". */
export function describeMemory(gpu: number, ram: number): string {
  const format = (bytes: number) => `${Math.max(0.1, bytes / 1024 ** 3).toFixed(1).replace('.0', '')} GB`;
  const parts = [gpu > 0 && `${format(gpu)} graphics`, ram > 0 && `${format(ram)} system`];
  return `${parts.filter(Boolean).join(' + ')} memory`;
}

/** Put a context length in everyday terms: a token is about 3/4 of a word, a page 500 words. */
export function describeContext(tokens: number): string {
  const pages = Math.round((tokens * 0.75) / 500);
  return pages <= 1 ? 'about 1 page' : `about ${pages.toLocaleString('en')} pages`;
}

export function formatParams(count: number): string {
  if (count >= 1e12) return `${(count / 1e12).toFixed(1)}T`;
  if (count >= 1e9) return `${(count / 1e9).toFixed(count < 1e10 ? 1 : 0).replace('.0', '')}B`;
  return `${Math.round(count / 1e6)}M`;
}

export const formatCount = (count: number) =>
  new Intl.NumberFormat('en', { notation: 'compact', maximumFractionDigits: 1 }).format(count);

export function formatAgo(iso: string, now = Date.now()): string {
  const days = Math.floor((now - new Date(iso).getTime()) / 86_400_000);
  if (days < 1) return 'today';
  if (days === 1) return 'yesterday';
  if (days < 30) return `${days} days ago`;
  const months = Math.floor(days / 30.4);
  if (months < 12) return months <= 1 ? '1 month ago' : `${months} months ago`;
  const years = Math.floor(days / 365);
  return years <= 1 ? '1 year ago' : `${years} years ago`;
}

export function formatTimeLeft(bytes: number, speed: number): string {
  if (speed <= 0) return '';
  const minutes = Math.ceil(bytes / speed / 60);
  return minutes < 60 ? `${minutes} min left` : `${(minutes / 60).toFixed(1)} h left`;
}

/** The part of a model id worth showing in tight spaces. */
export const modelName = (id: string) =>
  (id.split('/').pop() ?? id).replace(/(-\d{5}-of-\d{5})?\.gguf$/i, '');

export function groupByAge<T extends { updated_at: string; pinned: boolean }>(
  items: T[],
  now = new Date(),
): { label: string; items: T[] }[] {
  const midnight = new Date(now.getFullYear(), now.getMonth(), now.getDate()).getTime();
  const day = 86_400_000;
  const groups = [
    { label: 'Pinned', items: [] as T[] },
    { label: 'Today', items: [] as T[] },
    { label: 'Yesterday', items: [] as T[] },
    { label: 'Previous 7 days', items: [] as T[] },
    { label: 'Older', items: [] as T[] },
  ];
  for (const item of items) {
    const time = new Date(item.updated_at).getTime();
    const index = item.pinned
      ? 0
      : time >= midnight
        ? 1
        : time >= midnight - day
          ? 2
          : time >= midnight - 7 * day
            ? 3
            : 4;
    groups[index].items.push(item);
  }
  return groups.filter((group) => group.items.length > 0);
}
