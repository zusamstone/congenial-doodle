import clsx from 'clsx';

const BODY = 'M118 74C78 76 52 104 49 143c-2 26-9 42-17 57-7 14 5 24 19 17 9-5 16-4 23 4 9 11 22 11 31 1 7-8 16-8 23 0 9 11 23 11 32 0 7-8 15-9 24-3 14 9 27-2 21-17-6-14-11-30-13-56-3-41-30-70-74-72z';
const HAIR = 'M118 74c-22-8-34-32-18-42 15-9 28 14 18 42-2-30 10-56 28-50 18 7 2 38-28 50 22-14 46-15 49-1 2 9-11 13-22 9';
const ARM = 'M194 142c20 0 33-13 38-35';

export type Mood = 'waving' | 'thinking' | 'asleep';

/** The character from the app's icon (packaging/icon.svg). It never says anything words don't. */
export function Doodle({ mood = 'waving', moving = false, className }: {
  mood?: Mood;
  moving?: boolean;
  className?: string;
}) {
  const arm = moving && mood === 'waving' ? 'animate-wave origin-[194px_142px]' : undefined;
  return (
    <svg
      viewBox="14 8 234 232"
      fill="none"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
      className={clsx('shrink-0', moving && mood === 'thinking' && 'animate-bob', className)}
    >
      {/* A paper edge, so the ink also shows on dark colors. */}
      <g stroke="#fff">
        <path d={BODY} strokeWidth="28" />
        <path d={HAIR} strokeWidth="24" />
        {mood === 'waving' && <path d={ARM} strokeWidth="30" className={arm} />}
      </g>
      <g stroke="#241c46">
        {mood === 'waving' && <path d={ARM} strokeWidth="16" className={arm} />}
        <path d={BODY} fill="#5fd9b4" strokeWidth="13" />
        <path d={HAIR} strokeWidth="10" />
      </g>
      <g fill="#ff8a7a">
        <ellipse cx="80" cy="166" rx="13" ry="8" />
        <ellipse cx="164" cy="166" rx="13" ry="8" />
      </g>
      <g stroke="#241c46">
        {mood === 'waving' && (
          <>
            <path strokeWidth="18" d="M96 130l-1 14M147 129l1 14" />
            <path fill="#241c46" strokeWidth="9" d="M102 164c12 4 27 4 40-1-2 19-10 27-20 27s-18-9-20-26z" />
          </>
        )}
        {mood === 'thinking' && (
          <>
            <path strokeWidth="18" d="M104 122l-1 11M156 121l1 11" />
            <path strokeWidth="9" d="M113 168c6 5 12 5 18 0" />
          </>
        )}
        {mood === 'asleep' && (
          <>
            <path strokeWidth="9" d="M84 138c7 7 16 7 23 0M136 138c7 7 16 7 23 0" />
            <path strokeWidth="9" d="M113 170c6 4 12 4 18 0" />
          </>
        )}
      </g>
    </svg>
  );
}
