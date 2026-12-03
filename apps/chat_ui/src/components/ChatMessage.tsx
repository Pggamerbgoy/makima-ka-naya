import { memo, useMemo, useState } from 'react';
import ReactMarkdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import {
  AlertTriangle,
  Brain,
  Check,
  ChevronDown,
  ChevronRight,
  Clock,
  Copy,
  Cpu,
  Eye,
  FileText,
  Loader2,
  Paperclip,
  PanelRight,
  RotateCcw,
  ShieldAlert,
  Sparkles,
  Square,
  Terminal,
  WrapText,
  Wrench,
} from 'lucide-react';
import type { Artifact, ExecutionStep } from '../types';
import { ArtifactCard } from './ArtifactCard';
import { Button, StatusBadge } from './ui';

export type ChatAttachmentData = {
  id: string;
  name: string;
  size: number;
  mimeType?: string;
  textPreview?: string;
};

export type ChatMessageData = {
  id: string;
  role: 'user' | 'assistant';
  content: string;
  attachments?: ChatAttachmentData[];
  artifacts?: Artifact[];
  pending?: boolean;
  error?: string;
  createdAt?: number;
  suggestions?: string[];
  steps?: ExecutionStep[];
  currentStage?: string;
};

type Props = {
  message: ChatMessageData;
  copied?: boolean;
  onCopy?: (content: string, id?: string) => void;
  onRetry?: (message: ChatMessageData) => void;
  onCanvas?: (artifact: Artifact) => void;
  onFullscreen?: (artifact: Artifact) => void;
  onSelectSuggestion?: (suggestion: string) => void;
  onStop?: () => void;
  onPermissionResponse?: (callId: string, approved: boolean) => void;
  onOpenAttachment?: (att: ChatAttachmentData) => void;
};

function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

function formatTime(timestamp?: number): string {
  if (!timestamp) return '';
  const date = new Date(timestamp);
  return date.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit' });
}

function MakimaMonogram() {
  return (
    <svg width="14" height="14" viewBox="0 0 24 24" fill="none" aria-hidden="true">
      <rect x="2.5" y="2.5" width="19" height="19" rx="4" stroke="currentColor" strokeWidth="2" />
      <path
        d="M7 16V8L12 13L17 8V16"
        stroke="currentColor"
        strokeWidth="2.2"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
    </svg>
  );
}

const StepItem = memo(function StepItem({
  step,
  onPermissionResponse,
}: {
  step: ExecutionStep;
  onPermissionResponse?: (callId: string, approved: boolean) => void;
}) {
  const [expanded, setExpanded] = useState(false);
  const isAwaitingApproval = step.status === 'awaiting_approval';
  const permissionId = step.permission_id || step.id;

  const argsString = useMemo(() => {
    if (!step.arguments) return '';
    if (typeof step.arguments === 'string') return step.arguments;
    try {
      return JSON.stringify(step.arguments, null, 2);
    } catch {
      return String(step.arguments);
    }
  }, [step.arguments]);

  const resultString = useMemo(() => {
    if (step.result === undefined || step.result === null) return '';
    if (typeof step.result === 'string') return step.result;
    try {
      return JSON.stringify(step.result, null, 2);
    } catch {
      return String(step.result);
    }
  }, [step.result]);

  if (step.type === 'thought') {
    return (
      <div className="mk-step-item thought">
        <div className="mk-step-row" onClick={() => setExpanded((p) => !p)} role="button" tabIndex={0}>
          <Brain size={14} className="mk-accent-icon shrink-0" aria-hidden="true" />
          <span className="mk-step-name">Reasoning &amp; Plan</span>
          <span className="mk-step-snippet">{step.stage || 'Internal deliberation'}</span>
          <span className="mk-step-chevron">{expanded ? <ChevronDown size={13} /> : <ChevronRight size={13} />}</span>
        </div>
        {expanded && step.stage && (
          <div className="mk-step-details">
            <pre className="mk-step-code">{step.stage}</pre>
          </div>
        )}
      </div>
    );
  }

  return (
    <div className={`mk-step-item ${isAwaitingApproval ? 'is-awaiting' : ''}`}>
      <div
        className="mk-step-row is-interactive"
        onClick={() => setExpanded((p) => !p)}
        role="button"
        tabIndex={0}
      >
        <div className={`mk-step-node status-${step.status}`}>
          {step.status === 'running' ? (
            <Loader2 size={12} className="mk-spin" />
          ) : step.status === 'completed' ? (
            <Check size={12} />
          ) : step.status === 'awaiting_approval' ? (
            <ShieldAlert size={12} />
          ) : (
            <AlertTriangle size={12} />
          )}
        </div>
        <div className="mk-step-title">
          <Wrench size={13} className="mk-step-type-icon" aria-hidden="true" />
          <span className="mk-step-name">{step.name || 'Tool invocation'}</span>
          {step.durationMs !== undefined && (
            <span className="mk-mono-meta">{step.durationMs}ms</span>
          )}
        </div>
        <div className="mk-step-meta">
          <StatusBadge
            value={
              step.status === 'awaiting_approval'
                ? 'Approval required'
                : step.status === 'running'
                  ? 'Running'
                  : step.status === 'completed'
                    ? 'Success'
                    : 'Failed'
            }
            tone={
              step.status === 'completed'
                ? 'good'
                : step.status === 'running'
                  ? 'neutral'
                  : step.status === 'awaiting_approval'
                    ? 'warn'
                    : 'bad'
            }
          />
          <span className="mk-step-chevron">{expanded ? <ChevronDown size={13} /> : <ChevronRight size={13} />}</span>
        </div>
      </div>

      {isAwaitingApproval && onPermissionResponse && (
        <div className="mk-permission-card" role="alert">
          <div className="mk-permission-head">
            <ShieldAlert size={16} className="mk-warn-icon shrink-0" aria-hidden="true" />
            <div className="mk-permission-title-group">
              <strong>Privileged tool execution requested</strong>
              <p>Makima needs your confirmation before executing <code>{step.name}</code>.</p>
            </div>
          </div>
          {argsString && (
            <div className="mk-permission-args">
              <pre>{argsString}</pre>
            </div>
          )}
          <div className="mk-permission-actions">
            <Button
              className="is-good"
              onClick={(e) => {
                e.stopPropagation();
                onPermissionResponse(permissionId, true);
              }}
            >
              <Check size={13} aria-hidden="true" />
              <span>Approve Execution</span>
            </Button>
            <Button
              className="is-danger"
              onClick={(e) => {
                e.stopPropagation();
                onPermissionResponse(permissionId, false);
              }}
            >
              <AlertTriangle size={13} aria-hidden="true" />
              <span>Deny</span>
            </Button>
          </div>
        </div>
      )}

      {expanded && (
        <div className="mk-step-details">
          {argsString && (
            <div className="mk-step-detail-block">
              <span className="mk-mono-meta">Arguments:</span>
              <pre className="mk-step-code">{argsString}</pre>
            </div>
          )}
          {resultString && (
            <div className="mk-step-detail-block">
              <span className="mk-mono-meta">Result:</span>
              <pre className="mk-step-code">{resultString}</pre>
            </div>
          )}
          {step.error && (
            <div className="mk-step-detail-block error">
              <span className="mk-mono-meta">Error:</span>
              <pre className="mk-step-code text-bad">{step.error}</pre>
            </div>
          )}
        </div>
      )}
    </div>
  );
});

export const ChatMessage = memo(function ChatMessage({
  message,
  copied = false,
  onCopy,
  onRetry,
  onCanvas,
  onFullscreen,
  onSelectSuggestion,
  onStop,
  onPermissionResponse,
  onOpenAttachment,
}: Props) {
  const isUser = message.role === 'user';
  const hasSteps = Boolean(message.steps && message.steps.length > 0);
  const [stepsOpen, setStepsOpen] = useState(true);
  const [copiedCodeBlock, setCopiedCodeBlock] = useState<string | null>(null);
  const [wrappedBlocks, setWrappedBlocks] = useState<Record<string, boolean>>({});

  const handleCopyMessage = () => {
    if (onCopy) onCopy(message.content, message.id);
  };

  const handleCopyCode = async (code: string, blockId: string) => {
    try {
      await navigator.clipboard.writeText(code);
      setCopiedCodeBlock(blockId);
      window.setTimeout(() => setCopiedCodeBlock(null), 1400);
    } catch {
      // clipboard unavailable
    }
  };

  const artifacts = message.artifacts ?? [];
  const suggestions = message.suggestions ?? [];

  if (isUser) {
    return (
      <article className="mk-msg role-user" aria-label="User prompt">
        {message.attachments && message.attachments.length > 0 && (
          <div className="mk-msg-attachments">
            {message.attachments.map((att) => (
              <button
                key={att.id}
                type="button"
                className="mk-msg-attachment is-clickable"
                onClick={() => onOpenAttachment?.(att)}
                title={`Open and inspect ${att.name} in Canvas`}
                aria-label={`Open ${att.name} in Canvas`}
              >
                <Paperclip size={12} className="mk-accent-icon shrink-0" aria-hidden="true" />
                <span className="truncate">{att.name}</span>
                <span className="mk-mono-meta">({formatBytes(att.size)})</span>
                <Eye size={11} className="mk-eye-hint shrink-0" aria-hidden="true" />
              </button>
            ))}
          </div>
        )}
        <div className="mk-msg-content">
          <p className="whitespace-pre-wrap">{message.content}</p>
        </div>
        <div className="mk-msg-actions">
          <Button
            onClick={handleCopyMessage}
            title={copied ? 'Copied' : 'Copy prompt'}
            aria-label="Copy prompt"
          >
            {copied ? <Check size={12} aria-hidden="true" /> : <Copy size={12} aria-hidden="true" />}
            <span className="sr-only">Copy</span>
          </Button>
          {onRetry && (
            <Button
              onClick={() => onRetry(message)}
              title="Edit or retry this prompt"
              aria-label="Retry prompt"
            >
              <RotateCcw size={12} aria-hidden="true" />
              <span className="sr-only">Retry</span>
            </Button>
          )}
        </div>
      </article>
    );
  }

  // Assistant message
  return (
    <article className="mk-msg role-assistant" aria-label="Makima response">
      <header className="mk-msg-head">
        <div className="mk-msg-identity">
          <div className="mk-role-badge">
            <MakimaMonogram />
          </div>
          <span className="mk-role-name">Makima</span>
          {message.pending && (
            <span className="mk-chip-mini accent">
              <Loader2 size={10} className="mk-spin inline-block mr-1" />
              Active
            </span>
          )}
        </div>
        {message.createdAt && (
          <time className="mk-msg-time" dateTime={new Date(message.createdAt).toISOString()}>
            {formatTime(message.createdAt)}
          </time>
        )}
      </header>

      {/* Trajectory / Multi-agent execution steps */}
      {hasSteps && (
        <section className="mk-trajectory-accordion" aria-label="Agent execution trace">
          <button
            type="button"
            className="mk-trajectory-head"
            onClick={() => setStepsOpen((prev) => !prev)}
            aria-expanded={stepsOpen}
          >
            <div className="mk-trajectory-head-left">
              <Cpu size={13} className="mk-accent-icon" aria-hidden="true" />
              <span className="mk-trajectory-title">Execution Trajectory</span>
              <span className="mk-mono-meta">
                ({message.steps!.length} step{message.steps!.length === 1 ? '' : 's'})
              </span>
            </div>
            <span className="mk-trajectory-chevron">
              {stepsOpen ? <ChevronDown size={14} /> : <ChevronRight size={14} />}
            </span>
          </button>
          {stepsOpen && (
            <div className="mk-trajectory-body">
              {message.steps!.map((step) => (
                <StepItem
                  key={step.id}
                  step={step}
                  onPermissionResponse={onPermissionResponse}
                />
              ))}
            </div>
          )}
        </section>
      )}

      {/* Live stage banner if pending */}
      {message.pending && message.currentStage && (
        <div className="mk-active-stage-banner">
          <span className="mk-pulse-dot" aria-hidden="true" />
          <span className="mk-active-stage-text">{message.currentStage}</span>
        </div>
      )}

      {/* Error state if generation failed */}
      {message.error && (
        <div className="mk-inline-error my-3" role="alert">
          <AlertTriangle size={15} className="shrink-0 mk-bad-icon" aria-hidden="true" />
          <div className="flex-1">
            <strong>Error encountered during turn:</strong>
            <p className="mt-1 text-sm">{message.error}</p>
          </div>
          {onRetry && (
            <Button onClick={() => onRetry(message)}>
              <RotateCcw size={13} aria-hidden="true" />
              <span>Retry</span>
            </Button>
          )}
        </div>
      )}

      {/* Main Content Prose */}
      {message.content ? (
        <div className="mk-msg-content mk-prose">
          <ReactMarkdown
            remarkPlugins={[remarkGfm]}
            components={{
              code({ node, className, children, ...props }: any) {
                const match = /language-(\w+)/.exec(className || '');
                const codeString = String(children).replace(/\n$/, '');
                const isMultiLine = codeString.includes('\n') || Boolean(match);

                if (isMultiLine) {
                  const blockId = `code_${Math.abs(codeString.slice(0, 30).split('').reduce((a, b) => (a << 5) - a + b.charCodeAt(0), 0))}`;
                  const isCopied = copiedCodeBlock === blockId;
                  const isWrapped = Boolean(wrappedBlocks[blockId]);
                  const lang = match ? match[1] : 'text';

                  return (
                    <div className="mk-code-card">
                      <div className="mk-code-head">
                        <div className="mk-code-window-dots" aria-hidden="true">
                          <span className="mk-dot-red" />
                          <span className="mk-dot-yellow" />
                          <span className="mk-dot-green" />
                        </div>
                        <span className="mk-code-lang">{lang}</span>
                        <div className="mk-code-actions">
                          <button
                            type="button"
                            className={`mk-code-action-btn ${isWrapped ? 'is-active' : ''}`}
                            onClick={() =>
                              setWrappedBlocks((prev) => ({
                                ...prev,
                                [blockId]: !prev[blockId],
                              }))
                            }
                            title={isWrapped ? 'Disable word wrap' : 'Wrap long lines'}
                            aria-label={isWrapped ? 'Disable word wrap' : 'Wrap long lines'}
                          >
                            <WrapText size={12} aria-hidden="true" />
                            <span>{isWrapped ? 'Wrapped' : 'Wrap'}</span>
                          </button>
                          {onCanvas && (
                            <button
                              type="button"
                              className="mk-code-action-btn"
                              onClick={() =>
                                onCanvas({
                                  id: blockId,
                                  kind: 'code',
                                  title: `${lang.toUpperCase()} Snippet`,
                                  content: codeString,
                                  language: lang,
                                })
                              }
                              title="Open in Canvas"
                              aria-label="Open in Canvas"
                            >
                              <PanelRight size={12} aria-hidden="true" />
                              <span>Canvas</span>
                            </button>
                          )}
                          <button
                            type="button"
                            className="mk-code-copy-btn"
                            onClick={() => handleCopyCode(codeString, blockId)}
                            aria-label={`Copy ${lang} snippet`}
                          >
                            {isCopied ? <Check size={12} /> : <Copy size={12} />}
                            <span>{isCopied ? 'Copied' : 'Copy'}</span>
                          </button>
                        </div>
                      </div>
                      <pre className={`mk-code-body ${isWrapped ? 'is-wrapped' : ''}`}>
                        <code>{children}</code>
                      </pre>
                    </div>
                  );
                }

                return (
                  <code className="mk-inline-code" {...props}>
                    {children}
                  </code>
                );
              },
              table({ children }) {
                return (
                  <div className="mk-table-wrap">
                    <table className="mk-table">{children}</table>
                  </div>
                );
              },
              a({ href, children }) {
                return (
                  <a href={href} target="_blank" rel="noopener noreferrer" className="mk-link">
                    {children}
                  </a>
                );
              },
            }}
          >
            {message.content}
          </ReactMarkdown>
          {message.pending && <span className="mk-stream-cursor" aria-hidden="true" />}
        </div>
      ) : message.pending && !hasSteps ? (
        <div className="mk-generating-placeholder">
          <span className="mk-pulse-dot" aria-hidden="true" />
          <span className="mk-mono-meta">Generating response...</span>
        </div>
      ) : null}

      {/* Artifact Cards */}
      {artifacts.length > 0 && (
        <section className="mk-msg-artifacts" aria-label="Generated artifacts">
          {artifacts.map((artifact) => (
            <ArtifactCard
              key={artifact.id}
              artifact={artifact}
              onCanvas={onCanvas || (() => {})}
              onFullscreen={onFullscreen}
            />
          ))}
        </section>
      )}

      {/* Next turn suggestions */}
      {suggestions.length > 0 && onSelectSuggestion && (
        <div className="mk-suggestions-deck" aria-label="Suggested follow-ups">
          <span className="mk-suggestions-label">Suggested follow-ups:</span>
          <div className="mk-suggestions-pills">
            {suggestions.map((sug, idx) => (
              <button
                key={idx}
                type="button"
                className="mk-suggestion-chip"
                onClick={() => onSelectSuggestion(sug)}
              >
                <Sparkles size={11} aria-hidden="true" />
                <span>{sug}</span>
              </button>
            ))}
          </div>
        </div>
      )}

      {/* Action Bar */}
      <footer className="mk-msg-actions">
        <Button
          onClick={handleCopyMessage}
          title={copied ? 'Copied' : 'Copy response'}
          aria-label="Copy response"
        >
          {copied ? <Check size={13} aria-hidden="true" /> : <Copy size={13} aria-hidden="true" />}
          <span>{copied ? 'Copied' : 'Copy'}</span>
        </Button>
        {onRetry && !message.pending && (
          <Button onClick={() => onRetry(message)} title="Retry response" aria-label="Retry response">
            <RotateCcw size={13} aria-hidden="true" />
            <span>Retry</span>
          </Button>
        )}
        {message.pending && onStop && (
          <Button
            className="is-danger"
            onClick={onStop}
            title="Stop generation"
            aria-label="Stop generation"
          >
            <Square size={13} aria-hidden="true" />
            <span>Stop</span>
          </Button>
        )}
      </footer>
    </article>
  );
});
