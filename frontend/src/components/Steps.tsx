import { ChevronRight, FilePen, FileSearch, FileText, FolderOpen, TriangleAlert, type LucideIcon } from 'lucide-react';
import type { Step } from '@/types';

const WORDS: Record<string, { icon: LucideIcon; done: string }> = {
  list_files: { icon: FolderOpen, done: 'Looked at the list of files' },
  search: { icon: FileSearch, done: 'Searched the files' },
  read_file: { icon: FileText, done: 'Read' },
  edit_file: { icon: FilePen, done: 'Proposed a change to' },
  write_file: { icon: FilePen, done: 'Proposed the text of' },
};

function describe(step: Step): string {
  const words = WORDS[step.tool];
  const name = step.path ?? 'a file';
  if (!step.ok) return step.path ? `Something didn't work with ${name}` : "A step didn't work";
  if (!words) return step.tool;
  return step.path ? `${words.done} ${name}` : words.done;
}

/** What the model did in the workspace. While it works, the newest step shows. */
export function Steps({ steps, active = false }: { steps: Step[]; active?: boolean }) {
  const last = steps.at(-1);
  if (!last) return null;
  return (
    <details className="group mb-3 text-sm text-muted">
      <summary className="flex cursor-pointer list-none items-center gap-1.5 select-none hover:text-text">
        <FolderOpen className="size-4 shrink-0" aria-hidden="true" />
        <span className={active ? 'min-w-0 animate-pulse truncate' : 'min-w-0 truncate'}>
          {active ? describe(last) : `Worked in your files, ${steps.length} ${steps.length === 1 ? 'step' : 'steps'}`}
        </span>
        <ChevronRight className="size-4 shrink-0 transition-transform group-open:rotate-90" />
      </summary>
      <ol className="mt-2 ml-2 space-y-1.5 border-l-2 pl-4">
        {steps.map((step, index) => {
          const Icon = step.ok ? (WORDS[step.tool]?.icon ?? FileText) : TriangleAlert;
          return (
            <li key={index} className="flex items-center gap-2">
              <Icon className="size-3.5 shrink-0" aria-hidden="true" />
              <span className="min-w-0 break-words">{describe(step)}</span>
            </li>
          );
        })}
      </ol>
    </details>
  );
}
