import type { ReactNode } from 'react';
import { Doodle, type Mood } from './Doodle';

/** What a list shows when nothing is in it. */
export function EmptyState({ mood, title, children }: {
  mood: Mood;
  title: string;
  children?: ReactNode;
}) {
  return (
    <div className="flex flex-col items-center px-6 py-10 text-center">
      <Doodle mood={mood} className="mb-4 size-20" />
      <p className="font-medium">{title}</p>
      <div className="mt-1 max-w-sm text-sm text-muted">{children}</div>
    </div>
  );
}
