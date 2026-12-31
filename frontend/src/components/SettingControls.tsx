import type { ReactNode } from 'react';
import { Info } from './Info';

/** Says that the person chose this, and that it isn't the usual setting. */
export function Yours() {
  return <span className="rounded-full bg-accent px-2 py-px text-xs font-medium text-on-accent">Yours</span>;
}

export function Undo({ children, onClick }: { children: ReactNode; onClick: () => void }) {
  return (
    <button type="button" className="shrink-0 text-xs text-accent hover:underline" onClick={onClick}>
      {children}
    </button>
  );
}

/** The name of a setting, with its info icon, and what it is set to at the other end. */
export function SettingRow({ title, yours, info, children }: {
  title: string;
  yours?: boolean;
  info?: ReactNode;
  children?: ReactNode;
}) {
  return (
    <div className="flex flex-wrap items-center gap-x-1.5 text-sm">
      <h3 className="font-medium">{title}</h3>
      {info && <Info label={title}>{info}</Info>}
      {yours && <Yours />}
      <div className="ml-auto text-right text-muted">{children}</div>
    </div>
  );
}

export function SwitchRow({ title, yours, info, checked, disabled, onChange }: {
  title: string;
  yours?: boolean;
  info?: ReactNode;
  checked: boolean;
  disabled?: boolean;
  onChange: (checked: boolean) => void;
}) {
  return (
    <SettingRow title={title} yours={yours} info={info}>
      <input
        type="checkbox"
        role="switch"
        className="switch block disabled:cursor-not-allowed disabled:opacity-50"
        aria-label={title}
        checked={checked}
        disabled={disabled}
        onChange={(event) => onChange(event.target.checked)}
      />
    </SettingRow>
  );
}

/** What moving a slider up or down does. */
export function UpDown({ about, up, down, also }: { about: string; up: string; down: string; also?: string }) {
  return (
    <>
      <p>{about}</p>
      <p>
        <strong className="font-semibold text-text">Up:</strong> {up}
      </p>
      <p>
        <strong className="font-semibold text-text">Down:</strong> {down}
      </p>
      {also && <p>{also}</p>}
    </>
  );
}

interface SliderProps {
  title: string;
  value: number;
  /** What it says at the end of the row, when that is more than the number. */
  shown?: string;
  min: number;
  max: number;
  step: number;
  yours: boolean;
  info?: ReactNode;
  hint?: string;
  /** What the model's maker recommends, as a mark that can't be moved. */
  advice?: number;
  undo: string;
  onChange: (value: number | null) => void;
}

export function Slider({ title, value, shown, min, max, step, yours, info, hint, advice, undo, onChange }: SliderProps) {
  // A value from elsewhere still shows as what it is.
  const least = Math.min(min, value, advice ?? min);
  const most = Math.max(max, value, advice ?? max);
  const at = advice === undefined ? 0 : (advice - least) / (most - least);
  return (
    <div className="space-y-1">
      <SettingRow title={title} yours={yours} info={info}>
        {shown ?? value}
      </SettingRow>
      <div className="relative">
        <input
          type="range"
          className="block w-full accent-accent"
          aria-label={title}
          min={least}
          max={most}
          step={step}
          value={value}
          onChange={(event) => onChange(Number(event.target.value))}
        />
        {advice !== undefined && (
          // The handle is 16 pixels wide, so the ends of the scale are 8 pixels inside.
          <div className="pointer-events-none mx-2 h-5" aria-hidden>
            <span className="absolute top-0 h-4 w-0.5 -translate-x-1/2 bg-text" style={{ left: `calc(8px + (100% - 16px) * ${at})` }} />
            <span
              className="absolute top-4 text-xs whitespace-nowrap text-muted"
              style={{ left: `${at * 100}%`, transform: `translateX(-${at * 100}%)` }}
            >
              {advice}, the maker's advice
            </span>
          </div>
        )}
      </div>
      {(hint || yours) && (
        <div className="flex items-baseline justify-between gap-3">
          <p className="text-xs text-muted">{hint}</p>
          {yours && <Undo onClick={() => onChange(null)}>{undo}</Undo>}
        </div>
      )}
    </div>
  );
}
