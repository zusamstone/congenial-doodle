import { CircleHelp, CircleX, Cpu, Gauge, TriangleAlert, Zap, type LucideIcon } from 'lucide-react';
import clsx from 'clsx';
import type { Estimate, Fit } from '@/types';

const LABELS: Record<Fit, { text: string; hint: string; color: string; icon: LucideIcon }> = {
  gpu: {
    text: 'Fits your GPU',
    hint: 'Runs fully on your graphics card, which is fastest.',
    color: 'text-good bg-good/12',
    icon: Zap,
  },
  partial: {
    text: 'Fits, slower',
    hint: 'Too big for your graphics card alone, so the rest runs on the processor from system memory.',
    color: 'text-warn bg-warn/12',
    icon: Gauge,
  },
  cpu: {
    text: 'Fits, on processor',
    hint: 'Runs on your processor, without a graphics card.',
    color: 'text-warn bg-warn/12',
    icon: Cpu,
  },
  too_big: {
    text: 'Too big',
    hint: 'Needs more memory than this PC has.',
    color: 'text-bad bg-bad/12',
    icon: CircleX,
  },
  unknown: { text: 'Size unknown', hint: 'Open it to see its files.', color: 'text-muted bg-hover', icon: CircleHelp },
};

export function FitBadge({ model }: { model: Pick<Estimate, 'fit' | 'gpu_share' | 'over_gpu'> }) {
  const { text, hint, color, icon } = LABELS[model.fit];
  const share = Math.round(model.gpu_share * 100);
  let label = model.fit === 'partial' ? `Slower, ${share}% on GPU` : text;
  if (model.over_gpu) label = 'Too much for your GPU';
  const Icon = model.over_gpu ? TriangleAlert : icon;
  return (
    <span
      title={model.over_gpu ? 'Asks for more graphics memory than is free.' : hint}
      className={clsx('inline-flex items-center gap-1 rounded-md px-1.5 py-0.5 text-xs font-medium whitespace-nowrap', color)}
    >
      <Icon className="size-3" aria-hidden="true" />
      {label}
    </span>
  );
}
