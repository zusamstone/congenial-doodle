import { useEffect, useRef, useState } from 'react';
import type { ModelChoices, TestedSpeed } from '@/types';
import { api, errorText } from '@/utils/api';

export interface SpeedTest {
  testing: boolean;
  error: string | null;
  /** Null until these settings were tested. `saved` is null when both would run the same way. */
  result: { new: TestedSpeed; saved: TestedSpeed | null } | null;
  start: () => void;
  stop: () => void;
}

/**
 * Tries a model with the settings on the screen, and with the saved ones when those differ.
 * `runs` stands for the settings that decide the speed.
 */
export function useSpeedTest(id: string, draft: ModelChoices | null, runs: string): SpeedTest {
  const [testing, setTesting] = useState(false);
  const [found, setFound] = useState<{ runs: string; result: SpeedTest['result'] } | null>(null);
  const [error, setError] = useState<string | null>(null);
  const controller = useRef<AbortController | null>(null);
  useEffect(() => () => controller.current?.abort(), []);

  const run = async () => {
    const mine = new AbortController();
    controller.current = mine;
    setTesting(true);
    setError(null);
    setFound(null);
    try {
      const result = await api.post<SpeedTest['result']>(
        `/models/settings/test?${new URLSearchParams({ model: id })}`, draft, mine.signal,
      );
      setFound({ runs, result });
    } catch (caught) {
      if (!mine.signal.aborted) setError(errorText(caught));
    }
    if (!mine.signal.aborted) setTesting(false);
  };
  return {
    testing,
    error,
    // What was measured with other settings says nothing about these.
    result: found?.runs === runs ? found.result : null,
    start: () => void run(),
    stop: () => {
      controller.current?.abort();
      setTesting(false);
    },
  };
}
