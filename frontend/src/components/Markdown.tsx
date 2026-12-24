import { isValidElement, memo, useRef, useState, type ComponentProps, type ReactNode } from 'react';
import { Check, Copy } from 'lucide-react';
import ReactMarkdown from 'react-markdown';
import rehypeHighlight from 'rehype-highlight';
import rehypeKatex from 'rehype-katex';
import remarkGfm from 'remark-gfm';
import remarkMath from 'remark-math';
import 'katex/dist/katex.min.css';
import { markMath } from '@/utils/math';

/** The language a code block names, which react-markdown puts in a class. */
function languageOf(children: ReactNode): string {
  const props: unknown = isValidElement(children) ? children.props : null;
  const names = props && typeof props === 'object' && 'className' in props ? String(props.className) : '';
  return /language-(\S+)/.exec(names)?.[1] ?? 'text';
}

function CodeBlock({ children }: ComponentProps<'pre'>) {
  const pre = useRef<HTMLPreElement>(null);
  const [copied, setCopied] = useState(false);
  const copy = async () => {
    await navigator.clipboard.writeText(pre.current?.textContent ?? '');
    setCopied(true);
    setTimeout(() => setCopied(false), 1500);
  };
  return (
    <div className="overflow-hidden rounded-xl border bg-panel">
      <div className="flex items-center justify-between py-1 pr-1.5 pl-4 font-sans text-xs text-muted">
        {languageOf(children)}
        <button
          className="flex items-center gap-1.5 rounded-md px-2 py-1 hover:bg-hover hover:text-text"
          aria-label={copied ? 'Copied' : 'Copy code'}
          onClick={() => void copy()}
        >
          {copied ? <Check className="size-3.5" /> : <Copy className="size-3.5" />}
          {copied ? 'Copied' : 'Copy'}
        </button>
      </div>
      <pre ref={pre}>{children}</pre>
    </div>
  );
}

// react-markdown never renders raw HTML, so a model's output can't inject any.
export const Markdown = memo(function Markdown({ children }: { children: string }) {
  return (
    <div className="markdown reading">
      <ReactMarkdown
        remarkPlugins={[remarkGfm, [remarkMath, { singleDollarTextMath: false }]]}
        rehypePlugins={[rehypeHighlight, rehypeKatex]}
        components={{
          pre: CodeBlock,
          a: ({ children: text, href }) => (
            <a href={href} target="_blank" rel="noreferrer">
              {text}
            </a>
          ),
          // A remote image would tell its server that this chat was opened.
          img: ({ alt, src }) => (
            <a href={typeof src === 'string' ? src : undefined} target="_blank" rel="noreferrer">
              {alt || 'Image'}
            </a>
          ),
        }}
      >
        {markMath(children)}
      </ReactMarkdown>
    </div>
  );
});
