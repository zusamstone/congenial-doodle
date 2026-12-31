import { CircleStop, Hourglass } from 'lucide-react';
import { useApp } from '@/state/app';
import { modelName } from '@/utils/format';

/** Says what else uses the graphics card, when it matters: a message waits, or a job runs. */
export function CardNote() {
  const { engine, live, stopOtherUse } = useApp();
  const holder = engine?.card;
  const messageWaits = Boolean(live?.running && !live.text && !live.thinking && !live.picture);
  const shown = holder && (holder.kind === 'job' || (holder.kind === 'app' && messageWaits));
  const other = engine?.waiting?.find((one) => one.kind === 'app' && one.model && one.model !== engine.model);
  if (!shown && !other) return null;
  return (
    <div role="status" className="flex items-center gap-2 border-b bg-raised px-4 py-1.5 text-sm text-muted">
      <Hourglass className="size-4 shrink-0" aria-hidden="true" />
      {shown ? (
        <>
          <span className="min-w-0">
            {holder.kind === 'app'
              ? `${holder.label} is using ${holder.model ? modelName(holder.model) : 'the model'}.`
              : `${holder.label}.`}
            {messageWaits && ' Your message is next.'}
          </span>
          {holder.can_stop && (
            <button className="btn ml-auto shrink-0 hover:bg-hover" onClick={() => void stopOtherUse().catch(() => undefined)}>
              <CircleStop className="size-4" /> Stop it
            </button>
          )}
        </>
      ) : (
        other?.model && (
          <span className="min-w-0">
            {other.label} is waiting for {modelName(other.model)}. It gets its turn 2 minutes after your last reply.
          </span>
        )
      )}
    </div>
  );
}
