/**
 * Markdown — sanitized markdown renderer using react-markdown + remark-gfm + rehype-sanitize.
 * Spec: UI_SPEC.md 4.5, 8.
 * Never uses dangerouslySetInnerHTML. Wires code fences to CodeBlock, secures external links.
 */
import ReactMarkdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import rehypeSanitize from 'rehype-sanitize';
import clsx from 'clsx';
import { CodeBlock } from './CodeBlock';

export interface MarkdownProps {
  content: string;
  className?: string;
}

export function Markdown({ content, className }: MarkdownProps) {
  return (
    <div
      className={clsx(
        'text-sm text-ink leading-relaxed break-words font-sans space-y-2',
        className,
      )}
    >
      <ReactMarkdown
        remarkPlugins={[remarkGfm]}
        rehypePlugins={[rehypeSanitize]}
        components={{
          code({ className: codeClass, children, ...props }) {
            const match = /language-(\w+)/.exec(codeClass || '');
            const raw = String(children);
            const isInline = !match && !raw.includes('\n');

            if (isInline) {
              return (
                <code
                  className="rounded bg-raised border border-line px-1.5 py-0.5 text-xs font-mono text-ink"
                  {...props}
                >
                  {children}
                </code>
              );
            }

            return (
              <CodeBlock
                code={raw.replace(/\n$/, '')}
                language={match ? match[1] : undefined}
              />
            );
          },
          a({ href, children }) {
            return (
              <a
                href={href}
                target="_blank"
                rel="noopener noreferrer"
                className="text-accent underline underline-offset-2 hover:text-accent/80 transition-colors"
              >
                {children}
              </a>
            );
          },
          table({ children }) {
            return (
              <div className="overflow-x-auto my-2 rounded border border-line">
                <table className="w-full text-xs text-left border-collapse">
                  {children}
                </table>
              </div>
            );
          },
          th({ children }) {
            return (
              <th className="border-b border-line bg-panel p-2 font-semibold text-ink">
                {children}
              </th>
            );
          },
          td({ children }) {
            return (
              <td className="border-b border-line/50 p-2 text-ink-dim">
                {children}
              </td>
            );
          },
        }}
      >
        {content}
      </ReactMarkdown>
    </div>
  );
}
