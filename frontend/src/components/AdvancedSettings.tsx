import { useState } from 'react';
import type { ModelChoices, ModelSettingsInfo } from '@/types';
import { SettingRow, SwitchRow, Undo, UpDown } from './SettingControls';
import { WordChoice } from './WordChoice';

interface Props {
  info: ModelSettingsInfo;
  choices: ModelChoices;
  /** How many layers the app puts on the graphics card by itself. */
  automatic: number;
  change: (changes: Partial<ModelChoices>) => void;
}

const NAMES = ['top_k', 'top_p', 'min_p', 'repeat_penalty', 'seed', 'stop', 'gpu_layers', 'small_cache', 'expert_cache'] as const;

/** Everything most people never need, behind a switch that is off until it is wanted. */
export function AdvancedSettings({ info, choices, automatic, change }: Props) {
  const [shown, setShown] = useState(false);
  // One stop text per line. Kept as typed, so that a new line doesn't disappear.
  const [stop, setStop] = useState((choices.stop ?? []).join('\n'));
  const shownStop = choices.stop === null && !stop.trim() ? '' : stop;
  const { defaults, estimate, layers } = info;
  const recommended = info.recommended ?? {};
  const changed = NAMES.filter((name) => (choices[name] ?? null) !== null).length;

  return (
    <section className="space-y-4 border-t pt-4">
      <SwitchRow
        title="Advanced settings"
        info="Finer settings for how the model picks its words and uses the graphics card. Most people never need them. Each has an info icon that says what it does."
        checked={shown}
        onChange={setShown}
      />
      {!shown && changed > 0 && (
        <p className="text-xs text-muted">{changed} of your changes {changed === 1 ? 'is' : 'are'} in here.</p>
      )}
      {shown && (
        <>
          <WordChoice
            chosen={choices}
            usual={defaults}
            advice={recommended}
            undo={(name, usual) => (recommended[name] === undefined ? `Use the usual ${usual}` : "Use the maker's")}
            change={change}
          />

          <div className="space-y-1">
            <SettingRow
              title="Seed"
              yours={choices.seed !== null}
              info="Picks which random choices the model makes. The same number gives the same reply to the same question, which helps to compare settings. A higher number isn't better, only different. Empty takes a new one each time."
            />
            <input
              type="number"
              className="field"
              aria-label="Seed"
              placeholder="Random"
              min={0}
              max={4294967294}
              step={1}
              value={choices.seed ?? ''}
              onChange={(event) => change({ seed: event.target.value === '' ? null : Number(event.target.value) })}
            />
          </div>

          <div className="space-y-1">
            <SettingRow
              title="Stop at"
              yours={choices.stop !== null}
              info="The reply ends when the model writes one of these texts. Write one on each line."
            />
            <textarea
              className="field min-h-16"
              aria-label="Stop at"
              value={shownStop}
              onChange={(event) => {
                setStop(event.target.value);
                const lines = event.target.value.split('\n').filter((line) => line.trim());
                change({ stop: lines.length > 0 ? lines : null });
              }}
            />
          </div>

          {layers !== null && (
            <div className="space-y-1.5">
              <SwitchRow
                title="Let the app choose the layers"
                yours={choices.gpu_layers !== null}
                info={
                  <UpDown
                    about="A model is a stack of layers, and each runs on the graphics card or on the processor. The app puts as many on the card as fit."
                    up="more layers on the card, so replies are faster, until its memory is full. Then they get very slow, or the model doesn't load."
                    down="more of the card stays free, and replies are slower."
                  />
                }
                checked={choices.gpu_layers === null}
                onChange={(checked) => change({ gpu_layers: checked ? null : automatic })}
              />
              {choices.gpu_layers !== null && (
                <>
                  <input
                    type="range"
                    className="block w-full accent-accent"
                    aria-label="Layers on the graphics card"
                    min={0}
                    max={layers}
                    value={choices.gpu_layers}
                    onChange={(event) => change({ gpu_layers: Number(event.target.value) })}
                  />
                  <div className="flex justify-between gap-3 text-xs text-muted">
                    {choices.gpu_layers} of {layers} layers on the card
                    <Undo onClick={() => change({ gpu_layers: null })}>Let the app choose</Undo>
                  </div>
                </>
              )}
              {choices.gpu_layers === null && estimate.experts_in_ram && (
                <p className="text-xs text-muted">Now everything but some experts is on the card.</p>
              )}
            </div>
          )}

          <SwitchRow
            title="Use half the memory for the conversation (experimental)"
            yours={choices.small_cache !== null}
            info="Stores what the model remembers of a chat less precisely. That leaves room for a longer conversation or more layers on the graphics card. Answers can get slightly worse, and a few models don't load with it."
            checked={choices.small_cache ?? false}
            onChange={(checked) => change({ small_cache: checked || null })}
          />
          {info.has_experts && (
            <SwitchRow
              title="Keep the busiest experts on the graphics card (experimental)"
              yours={choices.expert_cache !== null}
              info="This model is made of many small experts, and each word uses a few. The engine then keeps the ones that are asked for most on the card, in the memory that is left. Replies can get faster. The engine must be recent, or nothing changes. Turn it off if the model stops loading or gets slower."
              checked={choices.expert_cache ?? false}
              onChange={(checked) => change({ expert_cache: checked || null })}
            />
          )}
        </>
      )}
    </section>
  );
}
