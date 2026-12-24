import { memo, useRef, useState, type ComponentProps } from 'react';
import { Check, Copy } from 'lucide-react';
import ReactMarkdown from 'react-markdown';
import rehypeHighlight from 'rehype-highlight';
import rehypeKatex from 'rehype-katex';
import remarkGfm from 'remark-gfm';
import remarkMath from 'remark-math';
import 'katex/dist/katex.min.css';
import { markMath } from '@/utils/math';

function CodeBlock({ children }: ComponentProps<'pre'>) {
  const pre = useRef<HTMLPreElement>(null);
  const [copied, setCopied] = useState(false);
  const copy = async () => {
    await navigator.clipboard.writeText(pre.current?.textContent ?? '');
    setCopied(true);
    setTimeout(() => setCopied(false), 1500);
  };
  return (
    <div className="group relative overflow-hidden rounded-xl bg-[#22272e] text-[#adbac7]">
      <button
        className="absolute top-2 right-2 rounded-md bg-white/10 p-1.5 text-white opacity-0 group-hover:opacity-100 hover:bg-white/20 focus-visible:opacity-100"
        aria-label={copied ? 'Copied' : 'Copy code'}
        onClick={() => void copy()}
      >
        {copied ? <Check className="size-4" /> : <Copy className="size-4" />}
      </button>
      <pre ref={pre}>{children}</pre>
    </div>
  );
}

// react-markdown never renders raw HTML, so a model's output can't inject any.
export const Markdown = memo(function Markdown({ children }: { children: string }) {
  return (
    <div className="markdown">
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
