import { useApp } from '@/state/app';
import type { EngineChoice } from '@/types';

/** What models run on. Only shown when the PC has a graphics card to choose about. */
export function EngineChoices({ busy }: { busy: boolean }) {
  const { engine, hardware, installEngine } = useApp();
  if (!hardware?.gpus.length || hardware.unified_memory || !engine) return null;
  const nvidia = hardware.gpus.some((gpu) => gpu.vendor === 'NVIDIA');
  return (
    <label className="block space-y-1.5">
      <span className="block text-sm font-medium">Run models on</span>
      <select
        className="field"
        disabled={busy}
        value={engine.wanted ?? 'auto'}
        onChange={(event) =>
          installEngine(event.target.value as EngineChoice).catch(() => undefined)
        }
      >
        <option value="auto">The graphics card, the way that works best</option>
        {nvidia && <option value="Vulkan">The graphics card, with Vulkan in place of CUDA</option>}
        <option value="CPU">The processor only</option>
      </select>
      <span className="block text-xs text-muted">
        Leave this alone unless replies fail or something else needs the graphics card. A change
        unloads the model and downloads the other engine, which can be several hundred megabytes.
      </span>
    </label>
  );
}
