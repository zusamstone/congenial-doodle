import { LoaderCircle } from 'lucide-react';
import type { TestedSpeed } from '@/types';
import type { SpeedTest } from './useSpeedTest';

/** A token is about three quarters of a word. */
const words = (speed: number) => {
  const count = speed * 0.75;
  return `${count >= 10 ? Math.round(count) : count.toFixed(1)} words a second`;
};

function Bar({ title, one, most, strong }: { title: string; one: TestedSpeed; most: number; strong?: boolean }) {
  return (
    <div className="grid grid-cols-[7rem_1fr_auto] items-center gap-3 text-xs">
      <span className={strong ? '' : 'text-muted'}>{title}</span>
      <div className="h-1.5 overflow-hidden rounded-full bg-hover">
        <div
          className={strong ? 'h-full rounded-full bg-accent' : 'h-full rounded-full bg-muted'}
          style={{ width: `${most ? ((one.speed ?? 0) / most) * 100 : 0}%` }}
        />
      </div>
      <span className={strong ? 'font-semibold' : 'text-muted'}>{one.speed ? words(one.speed) : "Didn't run"}</span>
    </div>
  );
}

export function SpeedButton({ test }: { test: SpeedTest }) {
  const look = 'text-xs font-semibold text-accent hover:underline';
  return test.testing ? (
    <button type="button" className={look} onClick={test.stop}>
      Stop the test
    </button>
  ) : (
    <button
      type="button"
      className={look}
      title="Loads the model and lets it write a short text. Nothing is saved."
      onClick={test.start}
    >
      {test.result ? 'Test again' : 'Test speed'}
    </button>
  );
}

export function SpeedResult({ test, guessing }: { test: SpeedTest; guessing: boolean }) {
  const { testing, result } = test;
  const problem = test.error ?? result?.new.error ?? result?.saved?.error;
  const most = Math.max(result?.new.speed ?? 0, result?.saved?.speed ?? 0);
  return (
    <div aria-live="polite" className="space-y-1.5 empty:hidden">
      {testing && (
        <p className="flex items-center gap-2 text-xs text-muted">
          <LoaderCircle className="size-3.5 shrink-0 animate-spin" />
          Loading the model and letting it write a short text. This can take a few minutes.
        </p>
      )}
      {result?.saved && <Bar title="Saved settings" one={result.saved} most={most} />}
      {result && <Bar title="These settings" one={result.new} most={most} strong />}
      {result && guessing && !result.new.guesses && !result.new.error && (
        <p className="text-xs text-warn">The engine couldn't guess ahead with this model, so it wrote without.</p>
      )}
      {problem && (
        <p role="alert" className="text-xs text-bad">
          {problem}
        </p>
      )}
    </div>
  );
}
