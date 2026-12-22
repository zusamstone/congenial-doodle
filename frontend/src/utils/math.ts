/** Code, where a dollar sign is only a dollar sign. An unfinished block counts too. */
const CODE = /(```[\s\S]*?(?:```|$)|~~~[\s\S]*?(?:~~~|$)|`[^`\n]*`)/;

/**
 * Models write formulas as \(x\), \[x\] or $x$. Turn those into $$x$$, the one form that
 * can't be mistaken for an amount of money.
 */
export function markMath(text: string): string {
  if (!/\\[([]|\$/.test(text)) return text;
  return text
    .split(CODE)
    .map((part, index) => (index % 2 ? part : inText(part)))
    .join('');
}

const inText = (text: string) =>
  text
    .replace(/\\\[([\s\S]+?)\\\]/g, (_, formula: string) => `\n$$\n${formula.trim()}\n$$\n`)
    .replace(/\\\((.+?)\\\)/g, (_, formula: string) => `$$${formula.trim()}$$`)
    .replace(
      /(?<![$\\\w])\$(?![\s$])([^$\n]*[^\s$\\])\$(?![$\w])/g,
      (whole, formula: string) =>
        // "$5 and $" is money. A formula has symbols, or is a single letter.
        /[\\^_=]|^[a-zA-Z]$/.test(formula) ? `$$${formula}$$` : whole,
    );
