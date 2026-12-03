import { useEffect, useMemo, useRef, useState } from 'react';
import { Bot, Check, ChevronDown, Search, Sparkles, X, Zap } from 'lucide-react';
import type { Backend } from '../types';

export interface ModelPickerProps {
  backends: Backend[];
  activeBackend: string;
  onSelect: (backendId: string) => void;
  disabled?: boolean;
}

const PROVIDER_NAMES: Record<string, string> = {
  gemini: 'Google Gemini',
  groq: 'Groq',
  ollama: 'Ollama (Local)',
  openrouter: 'OpenRouter',
  openai: 'OpenAI Compatible',
  dashscope: 'DashScope (Qwen)',
};

export function ModelPicker({
  backends,
  activeBackend,
  onSelect,
  disabled = false,
}: ModelPickerProps) {
  const [isOpen, setIsOpen] = useState(false);
  const [searchQuery, setSearchQuery] = useState('');
  const containerRef = useRef<HTMLDivElement>(null);
  const searchInputRef = useRef<HTMLInputElement>(null);
  const triggerRef = useRef<HTMLButtonElement>(null);
  const listRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!isOpen) return undefined;
    const handlePointerDown = (event: MouseEvent) => {
      if (containerRef.current && !containerRef.current.contains(event.target as Node)) {
        setIsOpen(false);
      }
    };
    document.addEventListener('mousedown', handlePointerDown);
    return () => document.removeEventListener('mousedown', handlePointerDown);
  }, [isOpen]);

  useEffect(() => {
    if (!isOpen) return undefined;
    const timer = window.setTimeout(() => searchInputRef.current?.focus(), 30);
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        event.preventDefault();
        setIsOpen(false);
        triggerRef.current?.focus();
        return;
      }
      if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
        const list = listRef.current;
        if (!list) return;
        const options = Array.from(list.querySelectorAll<HTMLButtonElement>('button[role="option"]'));
        if (!options.length) return;
        event.preventDefault();
        const activeIndex = options.indexOf(document.activeElement as HTMLButtonElement);
        const delta = event.key === 'ArrowDown' ? 1 : -1;
        const nextIndex = activeIndex === -1
          ? (delta > 0 ? 0 : options.length - 1)
          : (activeIndex + delta + options.length) % options.length;
        options[nextIndex]?.focus();
      }
    };
    window.addEventListener('keydown', handleKeyDown);
    return () => {
      window.clearTimeout(timer);
      window.removeEventListener('keydown', handleKeyDown);
    };
  }, [isOpen]);

  const activeModelObj = useMemo(
    () => backends.find((backend) => backend.id === activeBackend),
    [backends, activeBackend],
  );

  const activeLabel = activeModelObj ? activeModelObj.model || activeModelObj.id : 'Auto cascade';

  const groupedBackends = useMemo(() => {
    const query = searchQuery.toLowerCase().trim();
    const filtered = backends.filter((backend) => {
      if (!query) return true;
      return (
        (backend.model && backend.model.toLowerCase().includes(query)) ||
        backend.id.toLowerCase().includes(query) ||
        (backend.adapter && backend.adapter.toLowerCase().includes(query))
      );
    });

    const groups: Record<string, Backend[]> = {};
    for (const backend of filtered) {
      let groupKey = backend.adapter || 'other';
      const idLower = backend.id.toLowerCase();
      if (idLower.startsWith('groq') || idLower.includes('_groq_') || backend.adapter === 'groq') {
        groupKey = 'groq';
      } else if (idLower.startsWith('openrouter') || backend.adapter === 'openrouter') {
        groupKey = 'openrouter';
      } else if (idLower.startsWith('gemini') || idLower.includes('google') || backend.adapter === 'gemini') {
        groupKey = 'gemini';
      } else if (idLower.startsWith('ollama') || backend.adapter === 'ollama') {
        groupKey = 'ollama';
      } else if (idLower.includes('dashscope') || idLower.includes('alibaba') || idLower.includes('qwen')) {
        groupKey = 'dashscope';
      }

      const groupName = PROVIDER_NAMES[groupKey] || groupKey.charAt(0).toUpperCase() + groupKey.slice(1);
      if (!groups[groupName]) groups[groupName] = [];
      groups[groupName].push(backend);
    }
    return groups;
  }, [backends, searchQuery]);

  const showAutoCascade = useMemo(() => {
    const query = searchQuery.toLowerCase().trim();
    if (!query) return true;
    return 'auto cascade'.includes(query) || 'pareto'.includes(query) || 'frontier'.includes(query);
  }, [searchQuery]);

  const handleSelect = (backendId: string) => {
    onSelect(backendId);
    setIsOpen(false);
    triggerRef.current?.focus();
  };

  return (
    <div className="mk-picker" ref={containerRef}>
      <button
        ref={triggerRef}
        type="button"
        className={`mk-picker-trigger ${isOpen ? 'is-open' : ''}`}
        onClick={() => setIsOpen((open) => !open)}
        disabled={disabled}
        aria-haspopup="listbox"
        aria-expanded={isOpen}
        title={`Active model: ${activeLabel}`}
      >
        {activeBackend ? (
          <Bot size={14} className="shrink-0" aria-hidden="true" />
        ) : (
          <Sparkles size={14} className="mk-accent-icon shrink-0" aria-hidden="true" />
        )}
        <span className="mk-picker-label">{activeLabel}</span>
        {activeModelObj?.latency_tier && (
          <span className="mk-chip-mini">{activeModelObj.latency_tier}</span>
        )}
        <ChevronDown
          size={13}
          className={`mk-picker-chevron shrink-0 ${isOpen ? 'is-rotated' : ''}`}
          aria-hidden="true"
        />
      </button>

      {isOpen && (
        <div className="mk-picker-popover" role="listbox" aria-label="Select AI model">
          <div className="mk-picker-search-wrap">
            <Search size={14} className="mk-muted-icon shrink-0" aria-hidden="true" />
            <input
              ref={searchInputRef}
              value={searchQuery}
              onChange={(event) => setSearchQuery(event.target.value)}
              placeholder="Filter models or providers..."
              aria-label="Filter models"
            />
            {searchQuery && (
              <button
                type="button"
                className="mk-icon-clear"
                onClick={() => setSearchQuery('')}
                aria-label="Clear model search"
              >
                <X size={13} aria-hidden="true" />
              </button>
            )}
          </div>

          <div className="mk-picker-list" ref={listRef}>
            {showAutoCascade && (
              <button
                type="button"
                role="option"
                aria-selected={activeBackend === ''}
                className={`mk-picker-option ${activeBackend === '' ? 'is-selected' : ''}`}
                onClick={() => handleSelect('')}
              >
                <div className="mk-picker-option-body">
                  <div className="mk-picker-option-title">
                    <Sparkles size={13} className="mk-accent-icon shrink-0" aria-hidden="true" />
                    <strong>Auto cascade</strong>
                    <span className="mk-chip-mini accent">Pareto Router</span>
                  </div>
                  <small>Routes across ready providers with automatic failover</small>
                </div>
                {activeBackend === '' && <Check size={14} className="mk-accent-icon shrink-0" aria-hidden="true" />}
              </button>
            )}

            {Object.entries(groupedBackends).map(([providerName, items]) => (
              <div key={providerName} className="mk-picker-group">
                <div className="mk-picker-group-label">
                  <span>{providerName}</span>
                  <span>{items.length}</span>
                </div>
                {items.map((backend) => {
                  const isSelected = activeBackend === backend.id;
                  const statusTone = backend.available ? 'good' : backend.quota_exhausted ? 'warn' : 'bad';
                  return (
                    <button
                      type="button"
                      key={backend.id}
                      role="option"
                      aria-selected={isSelected}
                      className={`mk-picker-option ${isSelected ? 'is-selected' : ''} ${!backend.available ? 'is-dimmed' : ''}`}
                      onClick={() => handleSelect(backend.id)}
                    >
                      <span
                        className={`mk-dot tone-${statusTone} shrink-0`}
                        aria-hidden="true"
                      />
                      <div className="mk-picker-option-body">
                        <div className="mk-picker-option-title">
                          <strong>{backend.model || backend.id}</strong>
                          <span className="mk-chip-mini">{backend.adapter}</span>
                          {backend.latency_tier && (
                            <span className="mk-chip-mini">{backend.latency_tier}</span>
                          )}
                          {typeof backend.latency_ms === 'number' && (
                            <span className="mk-mono-meta">{backend.latency_ms}ms</span>
                          )}
                        </div>
                        <small>
                          {backend.available
                            ? 'Ready'
                            : backend.quota_exhausted
                              ? 'Quota exhausted (fallback active)'
                              : backend.status || 'Offline'}
                        </small>
                      </div>
                      {isSelected && <Check size={14} className="mk-accent-icon shrink-0" aria-hidden="true" />}
                    </button>
                  );
                })}
              </div>
            ))}

            {Object.keys(groupedBackends).length === 0 && !showAutoCascade && (
              <div className="mk-picker-empty">
                No models match &ldquo;{searchQuery}&rdquo;
              </div>
            )}
          </div>

          <div className="mk-picker-footer">
            <Zap size={12} className="mk-accent-icon shrink-0" aria-hidden="true" />
            <span>Failover stays enabled automatically if a preferred model hits rate limits.</span>
          </div>
        </div>
      )}
    </div>
  );
}
