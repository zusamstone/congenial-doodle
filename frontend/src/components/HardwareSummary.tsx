import { useEffect } from 'react';
import { Cpu } from 'lucide-react';
import { Link } from 'react-router-dom';
import { useApp } from '@/state/app';
import type { Hardware } from '@/types';
import { formatMemory, formatParams, formatSize } from '@/utils/format';

function advice(hardware: Hardware): string {
  const { guidance } = hardware;
  if (!guidance.gpu_params) {
    return guidance.max_params
      ? `Models up to about ${formatParams(guidance.max_params)} fit in memory. Smaller ones are much faster ${hardware.gpu_unusable ? 'on the processor' : 'without a graphics card'}.`
      : 'This PC has very little memory for running models.';
  }
  const best = `Best: up to about ${formatParams(guidance.gpu_params)} (${formatSize(guidance.gpu_size)}), fully on your graphics card.`;
  return guidance.max_params > guidance.gpu_params * 1.1
    ? `${best} Up to ${formatParams(guidance.max_params)} (${formatSize(guidance.max_size)}) works with system memory, but slower.`
    : best;
}

export function HardwareSummary() {
  const { hardware, engine, refreshHardware } = useApp();
  useEffect(() => {
    refreshHardware().catch(() => undefined);
  }, [refreshHardware]);
  if (!hardware) return <p className="text-sm text-muted">Checking your PC</p>;
  const gpus = hardware.gpus.map((gpu) =>
    hardware.unified_memory ? gpu.name : `${gpu.name}, ${formatMemory(gpu.vram_total)}`,
  );
  return (
    <div className="flex gap-3 rounded-xl border bg-raised p-4">
      <Cpu className="mt-0.5 size-5 shrink-0 text-accent" />
      <div className="text-sm">
        <p className="font-medium">
          {gpus.length ? gpus.join(' + ') : hardware.cpu_name} and {formatMemory(hardware.ram_total)} of memory
        </p>
        {hardware.gpu_unusable && engine?.wanted === 'CPU' && (
          <p className="mt-0.5 text-muted">
            You chose to run models on the processor, in{' '}
            <Link className="underline" to="/settings">
              Settings
            </Link>
            .
          </p>
        )}
        {hardware.gpu_unusable && engine?.wanted !== 'CPU' && (
          <p className="mt-0.5 text-warn">
            The engine can't use your graphics card, so models run on the processor. The reason is in{' '}
            <Link className="underline" to="/settings">
              Settings
            </Link>
            .
          </p>
        )}
        <p className="mt-0.5 text-muted">{advice(hardware)}</p>
      </div>
    </div>
  );
}
