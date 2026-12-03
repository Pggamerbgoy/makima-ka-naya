/**
 * CodeBlock — displays formatted code with language tag and clipboard copy.
 * Spec: UI_SPEC.md 4.5.
 */
import { useState } from 'react';
import { Check, Copy } from 'lucide-react';
import clsx from 'clsx';
import { copyToClipboard } from '../lib/clipboard';
import { IconButton } from './IconButton';

export interface CodeBlockProps {
  code: string;
  language?: string;
  className?: string;
}

export function CodeBlock({ code, language, className }: CodeBlockProps) {
  const [copied, setCopied] = useState(false);

  async function handleCopy() {
    if (await copyToClipboard(code)) {
      setCopied(true);
      setTimeout(() => setCopied(false), 2000);
    }
  }

  return (
    <div
      className={clsx(
        'rounded-md border border-line bg-raised overflow-hidden text-left my-2',
        className,
      )}
    >
      <div className="flex items-center justify-between px-3 py-1.5 border-b border-line bg-panel">
        <span className="text-xs font-mono text-ink-dim lowercase">
          {language || 'text'}
        </span>
        <IconButton
          label={copied ? 'Copied to clipboard' : 'Copy code'}
          size="sm"
          onClick={handleCopy}
        >
          {copied ? <Check size={13} className="text-ok" /> : <Copy size={13} />}
        </IconButton>
      </div>
      <pre className="p-3 overflow-x-auto text-xs font-mono text-ink leading-relaxed">
        <code>{code}</code>
      </pre>
    </div>
  );
}
