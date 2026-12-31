import { useEffect, useState } from 'react';
import { Check, Clock, Download, Heart, Search } from 'lucide-react';
import clsx from 'clsx';
import { useSearchParams } from 'react-router-dom';
import { Downloads } from '@/components/Downloads';
import { EmptyState } from '@/components/EmptyState';
import { FitBadge } from '@/components/FitBadge';
import { HardwareSummary } from '@/components/HardwareSummary';
import { ModelDetails } from '@/components/ModelDetails';
import type { Ability, HubModel, HubSort } from '@/types';
import { ABILITIES } from '@/utils/abilities';
import { api, errorText } from '@/utils/api';
import { formatAgo, formatCount, formatParams, formatSize } from '@/utils/format';

const SORTS: { value: HubSort; label: string }[] = [
  { value: 'trending', label: 'Trending' },
  { value: 'downloads', label: 'Most downloads' },
  { value: 'likes', label: 'Most likes' },
  { value: 'updated', label: 'Recently updated' },
  { value: 'created', label: 'Newest' },
];

const FILTERS = ABILITIES.filter((ability) => ability.searchable);

interface Page {
  models: HubModel[];
  next_cursor: string | null;
}
interface Results extends Page {
  key: string;
  error: string | null;
}

const EMPTY: Results = { key: '', models: [], next_cursor: null, error: null };
const MIN_VISIBLE = 12;
const MAX_PAGES = 4;
const fits = (model: HubModel) => model.fit !== 'too_big';
/** Whether a model can do everything that was asked for. */
const can = (model: HubModel, wanted: Ability[]) => wanted.every((ability) => model.abilities.includes(ability));

/**
 * Read on from a page until there are enough models to show. Popular models are often
 * too big, so with the filter on, one page can add very little.
 */
async function readPages(
  search: Record<string, string>,
  start: Page,
  enough: (models: HubModel[]) => boolean,
  signal?: AbortSignal,
): Promise<Page> {
  let { models, next_cursor } = start;
  for (let page = 0; next_cursor && page < MAX_PAGES && !enough(models); page++) {
    const query = new URLSearchParams({ ...search, cursor: next_cursor });
    const next: Page = await api.get<Page>(`/hub/search?${query}`, signal);
    const known = new Set(models.map((m) => m.id));
    models = [...models, ...next.models.filter((m) => !known.has(m.id))];
    next_cursor = next.next_cursor;
  }
  return { models, next_cursor };
}

function Row({ model, sort, selected, onSelect }: {
  model: HubModel;
  sort: HubSort;
  selected: boolean;
  onSelect: () => void;
}) {
  const date = sort === 'created' ? model.created_at : model.updated_at;
  return (
    <button
      className={clsx('w-full rounded-xl px-4 py-3 text-left hover:bg-hover', selected && 'bg-hover')}
      aria-current={selected}
      onClick={onSelect}
    >
      <span className="flex items-start gap-3">
        <span className="min-w-0 flex-1">
          <span className="block truncate font-medium">{model.name}</span>
          <span className="block truncate text-sm text-muted">{model.author}</span>
        </span>
        <FitBadge model={model} />
      </span>
      <span className="mt-1.5 flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-muted">
        {model.params && (
          <span>
            {formatParams(model.params)}
            {model.typical_size && `, about ${formatSize(model.typical_size)}`}
          </span>
        )}
        <span className="flex items-center gap-1" title="Downloads last month">
          <Download className="size-3.5" /> {formatCount(model.downloads)}
        </span>
        <span className="flex items-center gap-1" title="Likes">
          <Heart className="size-3.5" /> {formatCount(model.likes)}
        </span>
        {FILTERS.filter((ability) => model.abilities.includes(ability.value)).map((ability) => (
          <span key={ability.value} className="flex items-center gap-1" title={ability.about}>
            <ability.icon className="size-3.5" aria-hidden="true" /> {ability.short}
          </span>
        ))}
        {model.qat && (
          <span title="Trained with compression in mind, so small versions of it lose less quality than usual">
            QAT
          </span>
        )}
        {date && <span className="flex items-center gap-1"><Clock className="size-3.5" aria-hidden="true" /> {`${sort === 'created' ? 'Added' : 'Updated'} ${formatAgo(date)}`}</span>}
      </span>
    </button>
  );
}

/** The shape of the results, so the page doesn't jump when they arrive. */
function RowsLoading() {
  return (
    <div role="status" className="-mx-2 animate-pulse">
      <span className="sr-only">Searching</span>
      {[52, 68, 44, 60, 48].map((width) => (
        <div key={width} className="space-y-2.5 px-4 py-3.5">
          <div className="h-4 rounded bg-hover" style={{ width: `${width}%` }} />
          <div className="h-3 w-1/4 rounded bg-hover" />
          <div className="h-3 w-3/5 rounded bg-hover" />
        </div>
      ))}
    </div>
  );
}

export function DiscoverPage() {
  const [params, setParams] = useSearchParams();
  const query = params.get('q') ?? '';
  const sort = SORTS.find((s) => s.value === params.get('sort'))?.value ?? 'trending';
  const onlyFitting = params.get('fits') !== 'all';
  const asked = params.get('can')?.split(',') ?? [];
  const wanted = FILTERS.map((ability) => ability.value).filter((ability) => asked.includes(ability));
  const abilities = wanted.join(',');
  const selected = params.get('model');

  const [text, setText] = useState(query);
  const [results, setResults] = useState<Results>(EMPTY);
  const [loadingMore, setLoadingMore] = useState(false);
  const [attempt, setAttempt] = useState(0);
  const key = `${sort}:${abilities}:${query}:${attempt}`;

  const update = (changes: Record<string, string | null>, replace = false) =>
    setParams(
      (current) => {
        const next = new URLSearchParams(current);
        for (const [name, value] of Object.entries(changes)) {
          if (value) next.set(name, value);
          else next.delete(name);
        }
        return next;
      },
      { replace },
    );

  // Search shortly after typing stops.
  useEffect(() => {
    if (text.trim() === query) return;
    const timer = setTimeout(() => {
      setParams(
        (current) => {
          const next = new URLSearchParams(current);
          if (text.trim()) next.set('q', text.trim());
          else next.delete('q');
          next.delete('model');
          return next;
        },
        { replace: true },
      );
    }, 350);
    return () => clearTimeout(timer);
  }, [text, query, setParams]);

  useEffect(() => {
    const controller = new AbortController();
    const needed = abilities ? (abilities.split(',') as Ability[]) : [];
    api
      .get<Page>(`/hub/search?${new URLSearchParams({ q: query, sort })}`, controller.signal)
      .then((page) =>
        readPages({ q: query, sort }, page, (models) =>
          models.filter((m) => fits(m) && can(m, needed)).length >= MIN_VISIBLE, controller.signal),
      )
      .then((page) => setResults({ ...page, key, error: null }))
      .catch((caught) => {
        if (!controller.signal.aborted) setResults({ ...EMPTY, key, error: errorText(caught) });
      });
    return () => controller.abort();
  }, [query, sort, abilities, key]);

  const loading = results.key !== key;
  const able = results.models.filter((model) => can(model, wanted));
  const visible = onlyFitting ? able.filter(fits) : able;
  const hidden = able.length - visible.length;

  const loadMore = async () => {
    setLoadingMore(true);
    try {
      const count = (models: HubModel[]) =>
        models.filter((m) => can(m, wanted) && (!onlyFitting || fits(m))).length;
      const target = visible.length + MIN_VISIBLE;
      const more = await readPages({ q: query, sort }, results, (m) => count(m) >= target);
      const page = { ...more, key, error: null };
      setResults((current) => (current.key === key ? page : current));
    } catch (caught) {
      setResults((current) => ({ ...current, error: errorText(caught) }));
    } finally {
      setLoadingMore(false);
    }
  };

  return (
    <div className="flex h-full">
      <div className={clsx('min-w-0 flex-1 overflow-y-auto', selected && 'hidden lg:block')}>
        <div className="mx-auto max-w-3xl space-y-4 px-5 pt-3 pb-10">
          <h1 className="text-xl font-semibold">Find models</h1>
          <HardwareSummary />
          <Downloads />
          <div className="relative">
            <Search className="absolute top-1/2 left-3 size-4 -translate-y-1/2 text-muted" />
            <input
              className="field py-2.5 pl-9"
              type="search"
              placeholder="Search by name or author, such as qwen or gemma"
              aria-label="Search models"
              value={text}
              onChange={(event) => setText(event.target.value)}
            />
          </div>
          <div className="flex flex-wrap items-center justify-between gap-3 text-sm">
            <label className="flex items-center gap-2">
              Sort by
              <select
                className="field w-auto py-1.5"
                value={sort}
                onChange={(event) => update({ sort: event.target.value })}
              >
                {SORTS.map((option) => (
                  <option key={option.value} value={option.value}>
                    {option.label}
                  </option>
                ))}
              </select>
            </label>
            <label className="flex items-center gap-2">
              <input
                type="checkbox"
                className="size-4 accent-accent"
                checked={onlyFitting}
                onChange={(event) => update({ fits: event.target.checked ? null : 'all' })}
              />
              Only models that fit this PC
            </label>
          </div>
          <div role="group" aria-label="Only show models that can" className="flex flex-wrap gap-2 text-sm">
            {FILTERS.map(({ value, label, about, icon: Icon }) => {
              const on = wanted.includes(value);
              const next = on ? wanted.filter((other) => other !== value) : [...wanted, value];
              return (
                <button
                  key={value}
                  className={clsx(
                    'flex items-center gap-1.5 rounded-full border px-3 py-1.5',
                    on ? 'border-accent bg-hover font-medium' : 'text-muted hover:bg-hover',
                  )}
                  aria-pressed={on}
                  title={about}
                  onClick={() => update({ can: next.join(',') || null })}
                >
                  {on ? <Check className="size-3.5" aria-hidden="true" /> : <Icon className="size-3.5" aria-hidden="true" />}
                  {label}
                </button>
              );
            })}
          </div>
          {loading ? (
            <RowsLoading />
          ) : (
            <div className="-mx-2 space-y-0.5">
              {visible.map((model) => (
                <Row
                  key={model.id}
                  model={model}
                  sort={sort}
                  selected={model.id === selected}
                  onSelect={() => update({ model: model.id }, Boolean(selected))}
                />
              ))}
              {visible.length === 0 && !results.error && (
                <EmptyState
                  mood="thinking"
                  title={hidden ? 'The models found so far are too big for this PC.' : 'No models match.'}
                >
                  Try another name, or fewer words.
                </EmptyState>
              )}
              {hidden > 0 && (
                <p className="px-4 pt-2 text-xs text-muted">
                  {hidden} hidden because {hidden === 1 ? "it's" : "they're"} too big.
                </p>
              )}
            </div>
          )}
          {results.error && !loading && (
            <div role="alert" className="space-y-3 text-sm">
              <p className="text-bad">{results.error}</p>
              {!results.next_cursor && (
                <button className="btn-plain" onClick={() => setAttempt(attempt + 1)}>
                  Try again
                </button>
              )}
            </div>
          )}
          {!loading && results.next_cursor && (
            <button className="btn-plain w-full" disabled={loadingMore} onClick={() => void loadMore()}>
              {loadingMore ? 'Loading' : 'Show more'}
            </button>
          )}
        </div>
      </div>
      {selected && (
        <aside className="w-full shrink-0 overflow-y-auto border-l lg:w-[26rem]" aria-label="Model details">
          <ModelDetails key={selected} id={selected} onClose={() => update({ model: null })} />
        </aside>
      )}
    </div>
  );
}
