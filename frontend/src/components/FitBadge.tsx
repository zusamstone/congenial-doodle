import clsx from 'clsx';
import type { Estimate, Fit } from '@/types';

const LABELS: Record<Fit, { text: string; hint: string; color: string }> = {
  gpu: {
    text: 'Fits your GPU',
    hint: 'Runs fully on your graphics card, which is fastest.',
    color: 'text-good bg-good/12',
  },
  partial: {
    text: 'Fits, slower',
    hint: 'Too big for your graphics card alone, so the rest runs on the processor from system memory.',
    color: 'text-warn bg-warn/12',
  },
  cpu: {
    text: 'Fits, on processor',
    hint: 'Runs on your processor, because no graphics card was found.',
    color: 'text-warn bg-warn/12',
  },
  too_big: {
    text: 'Too big',
    hint: 'Needs more memory than this PC has.',
    color: 'text-bad bg-bad/12',
  },
  unknown: { text: 'Size unknown', hint: 'Open it to see its files.', color: 'text-muted bg-hover' },
};

export function FitBadge({ model }: { model: Pick<Estimate, 'fit' | 'gpu_share'> }) {
  const { text, hint, color } = LABELS[model.fit];
  const share = Math.round(model.gpu_share * 100);
  const split = model.gpu_share >= 0.5 ? 'Slower' : 'Much slower';
  return (
    <span
      title={hint}
      className={clsx('rounded-md px-1.5 py-0.5 text-xs font-medium whitespace-nowrap', color)}
    >
      {model.fit === 'partial' ? `${split}, ${share}% on GPU` : text}
    </span>
  );
}
