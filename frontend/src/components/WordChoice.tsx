import { Slider, UpDown } from './SettingControls';

export type WordChoices = Partial<Record<'top_k' | 'top_p' | 'min_p' | 'repeat_penalty', number | null>>;
type Name = keyof WordChoices;

const SLIDERS: { name: Name; title: string; min: number; max: number; step: number; off: number; about: string; up: string; down: string; also: string }[] = [
  {
    name: 'top_k', title: 'Top K', min: 0, max: 100, step: 1, off: 0,
    about: 'How many of the likeliest next words the model may choose from.',
    up: 'more words to choose from, so replies vary more.',
    down: 'fewer words, so replies are safer and more predictable. At 1 it always takes the likeliest word.',
    also: '0 turns the limit off.',
  },
  {
    name: 'top_p', title: 'Top P', min: 0.05, max: 1, step: 0.05, off: 1,
    about: 'The model takes the likeliest words until their chances add up to this, and chooses from those.',
    up: 'rarer words can appear, so replies vary more.',
    down: 'only the safest words are left, so replies are more focused and can get dull.',
    also: '1 turns it off.',
  },
  {
    name: 'min_p', title: 'Min P', min: 0, max: 0.5, step: 0.01, off: 0,
    about: 'Leaves out words that are far less likely than the best one. At 0.1, a word needs at least a tenth of its chance.',
    up: 'more words are left out, so replies are more focused. This one works the other way round from Top P.',
    down: 'rarer words stay, so replies vary more.',
    also: '0 turns it off.',
  },
  {
    name: 'repeat_penalty', title: 'Repeat penalty', min: 1, max: 1.5, step: 0.05, off: 1,
    about: 'Makes words that were just used less likely to come again.',
    up: 'less repetition. Too high, and the model avoids words it needs, which hurts code and lists.',
    down: 'the model may repeat itself more.',
    also: '1 turns it off. Try 1.1 when a model goes in circles.',
  },
];

export const CREATIVITY = (
  <UpDown
    about="How freely the model picks its next word."
    up="less likely words come up more often, so replies vary more. Good for ideas and stories. Too high, and it drifts or makes things up."
    down="the likeliest word nearly always wins, so replies are focused and almost the same each time. Good for facts and code."
  />
);

/** The finer settings for how a model picks its words, for a model or for one chat. */
export function WordChoice({ chosen, usual, advice, undo, change }: {
  chosen: WordChoices;
  /** What applies where nothing was chosen. */
  usual: WordChoices;
  advice?: WordChoices;
  undo: (name: Name, usual: number) => string;
  change: (changes: WordChoices) => void;
}) {
  return SLIDERS.map(({ name, title, min, max, step, off, ...text }) => {
    const otherwise = usual[name] ?? off;
    const value = chosen[name] ?? otherwise;
    return (
      <Slider
        key={name}
        title={title}
        value={value}
        shown={value === off ? `${value}, off` : `${value}`}
        min={min}
        max={max}
        step={step}
        yours={(chosen[name] ?? null) !== null}
        info={<UpDown {...text} />}
        advice={advice?.[name] ?? undefined}
        undo={undo(name, otherwise)}
        onChange={(next) => change({ [name]: next })}
      />
    );
  });
}
