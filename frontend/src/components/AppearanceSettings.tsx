import { useId, useState, type ReactNode } from 'react';
import clsx from 'clsx';
import { isDark, readAppearance, saveAppearance, SCHEMES, type Appearance } from '@/utils/appearance';

const SCHEME_NAMES: Record<Appearance['scheme'], string> = {
  mint: 'Mint', clay: 'Clay', graphite: 'Graphite', sepia: 'Sepia', contrast: 'High contrast',
};

/** A window in miniature, drawn in the colors of a scheme. */
function Preview({ scheme, dark }: { scheme: Appearance['scheme']; dark: boolean }) {
  return (
    <span
      data-scheme={scheme}
      className={clsx('flex h-16 forced-color-adjust-none overflow-hidden rounded-lg border border-line bg-bg', dark && 'dark')}
    >
      <span className="w-1/4 space-y-1 border-r border-line bg-panel p-1.5">
        <span className="block h-1 rounded-full bg-text" />
        <span className="block h-1 rounded-full bg-muted/60" />
        <span className="block h-1 rounded-full bg-muted/60" />
      </span>
      <span className="flex flex-1 flex-col gap-1.5 p-2">
        <span className="h-2.5 w-1/2 self-end rounded-full bg-bubble" />
        <span className="h-1 w-5/6 rounded-full bg-text/70" />
        <span className="h-1 w-2/3 rounded-full bg-text/70" />
        <span className="mt-auto flex h-3.5 items-center justify-end rounded-full border border-line bg-raised px-0.5">
          <span className="size-2.5 rounded-full bg-accent" />
        </span>
      </span>
    </span>
  );
}

function Choices<T extends string>({ title, hint, value, options, onChange }: {
  title: string;
  hint?: string;
  value: T;
  options: { value: T; label: ReactNode }[];
  onChange: (value: T) => void;
}) {
  const name = useId();
  return (
    <fieldset className="flex flex-wrap items-center justify-between gap-x-6 gap-y-2">
      <legend className="float-left text-sm font-medium">
        {title}
        {hint && <span className="block text-xs font-normal text-muted">{hint}</span>}
      </legend>
      <div className="flex rounded-lg border bg-panel p-0.5">
        {options.map((option) => (
          <label
            key={option.value}
            className="cursor-pointer rounded-md border border-transparent px-3 py-1 text-sm text-muted hover:text-text has-checked:border-line has-checked:bg-raised has-checked:text-text has-focus-visible:outline-2 has-focus-visible:outline-accent"
          >
            <input
              type="radio"
              className="sr-only"
              name={name}
              checked={option.value === value}
              onChange={() => onChange(option.value)}
            />
            {option.label}
          </label>
        ))}
      </div>
    </fieldset>
  );
}

export function AppearanceSettings() {
  const [look, setLook] = useState(readAppearance);
  const change = (changes: Partial<Appearance>) => {
    const next = { ...look, ...changes };
    setLook(next);
    saveAppearance(next);
  };
  return (
    <>
      <Choices
        title="Light or dark"
        hint="System follows your Windows setting."
        value={look.mode}
        options={[
          { value: 'system', label: 'System' },
          { value: 'light', label: 'Light' },
          { value: 'dark', label: 'Dark' },
        ]}
        onChange={(mode) => change({ mode })}
      />
      <fieldset>
        <legend className="mb-2 text-sm font-medium">Colors</legend>
        <div className="grid grid-cols-2 gap-3 sm:grid-cols-3">
          {SCHEMES.map((scheme) => (
            <label
              key={scheme}
              className="cursor-pointer rounded-xl border p-1.5 text-sm hover:bg-hover has-checked:border-accent has-checked:ring-1 has-checked:ring-accent has-focus-visible:outline-2 has-focus-visible:outline-offset-2 has-focus-visible:outline-accent"
            >
              <input
                type="radio"
                className="sr-only"
                name="scheme"
                checked={scheme === look.scheme}
                onChange={() => change({ scheme })}
              />
              <Preview scheme={scheme} dark={isDark(look.mode)} />
              <span className="block px-1 pt-1.5 pb-0.5">{SCHEME_NAMES[scheme]}</span>
            </label>
          ))}
        </div>
      </fieldset>
      <Choices
        title="Text size in chats"
        value={look.size}
        options={[
          { value: 'small', label: 'Small' },
          { value: 'normal', label: 'Normal' },
          { value: 'large', label: 'Large' },
          { value: 'larger', label: 'Larger' },
        ]}
        onChange={(size) => change({ size })}
      />
      <Choices
        title="Font in chats"
        value={look.font}
        options={[
          { value: 'sans', label: 'Plain' },
          { value: 'serif', label: <span className="font-serif">Book</span> },
        ]}
        onChange={(font) => change({ font })}
      />
      <label className="flex items-center justify-between gap-6">
        <span className="text-sm font-medium">
          Less motion
          <span className="block text-xs font-normal text-muted">
            Turns off animations. They are always off when Windows asks for that.
          </span>
        </span>
        <input
          type="checkbox"
          className="switch"
          checked={look.motion === 'less'}
          onChange={(event) => change({ motion: event.target.checked ? 'less' : 'system' })}
        />
      </label>
    </>
  );
}
