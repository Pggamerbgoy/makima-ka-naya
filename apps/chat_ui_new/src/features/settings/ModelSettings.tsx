import { useEffect, useId, useMemo, useState } from 'react';
import { Select, type SelectOption } from '../../components/Select';
import { Slider } from '../../components/Slider';
import { api } from '../../protocol/api';
import type { Backend, ThinkingMode, UiSettings } from '../../protocol/types';

interface ModelSettingsProps {
  settings: UiSettings;
  onChange: (patch: Partial<UiSettings>) => Promise<boolean> | void;
}

const THINKING_OPTIONS: SelectOption[] = [
  { value: 'auto', label: 'Auto (Provider decides)' },
  { value: 'on', label: 'On (Deep reasoning enabled)' },
  { value: 'off', label: 'Off (Standard direct response)' },
];

export function ModelSettings({ settings, onChange }: ModelSettingsProps) {
  const promptId = useId();
  const [backends, setBackends] = useState<Record<string, Backend>>({});
  const [promptDraft, setPromptDraft] = useState(settings.system_prompt);

  useEffect(() => {
    setPromptDraft(settings.system_prompt);
  }, [settings.system_prompt]);

  useEffect(() => {
    let cancelled = false;
    if (typeof api.status !== 'function') return;
    api
      .status()
      .then((res) => {
        if (!cancelled && res.providers?.backends) {
          setBackends(res.providers.backends);
        }
      })
      .catch(() => {
        /* Fallback to Automatic / saved backend value */
      });
    return () => {
      cancelled = true;
    };
  }, []);

  const backendOptions = useMemo<SelectOption[]>(() => {
    const opts: SelectOption[] = [{ value: '', label: 'Auto (Capability routing)' }];
    for (const [id, entry] of Object.entries(backends)) {
      const suffix = entry.available ? '' : ' (unavailable)';
      opts.push({
        value: id,
        label: entry.model ? `${id} — ${entry.model}${suffix}` : `${id}${suffix}`,
      });
    }
    if (settings.active_backend && !opts.some((o) => o.value === settings.active_backend)) {
      opts.push({
        value: settings.active_backend,
        label: `${settings.active_backend} (configured)`,
      });
    }
    return opts;
  }, [backends, settings.active_backend]);

  const commitPrompt = () => {
    const next = promptDraft.slice(0, 8000);
    if (next !== settings.system_prompt) {
      void onChange({ system_prompt: next });
    }
  };

  return (
    <div className="space-y-4">
      <div className="max-w-md">
        <Select
          label="Active Backend"
          value={settings.active_backend}
          options={backendOptions}
          onChange={(e) => void onChange({ active_backend: e.target.value })}
        />
        <p className="mt-1 text-[11px] text-ink-dim">
          Default model endpoint. Auto delegates routing to backend capability selection.
        </p>
      </div>

      <div className="max-w-xs">
        <Select
          label="Thinking Mode"
          value={settings.thinking_mode}
          options={THINKING_OPTIONS}
          onChange={(e) => void onChange({ thinking_mode: e.target.value as ThinkingMode })}
        />
      </div>

      <div className="max-w-md">
        <Slider
          label="Max Turns (1 - 100)"
          min={1}
          max={100}
          step={1}
          value={settings.max_turns}
          onChange={(val) =>
            void onChange({ max_turns: Math.min(100, Math.max(1, Math.round(val))) })
          }
        />
      </div>

      <div className="max-w-md">
        <Slider
          label="Temperature (0.0 - 2.0)"
          min={0}
          max={2}
          step={0.1}
          value={settings.temperature}
          onChange={(val) =>
            void onChange({
              temperature: Math.min(2, Math.max(0, Number(val.toFixed(1)))),
            })
          }
        />
        <p className="mt-1 text-[11px] text-ink-dim">
          Lower values produce deterministic output; higher values increase randomness.
        </p>
      </div>

      <div>
        <div className="flex items-center justify-between mb-1">
          <label htmlFor={promptId} className="text-xs font-medium text-ink-dim">
            System Prompt (max 8000 chars)
          </label>
          <span
            className={`font-mono text-[11px] ${
              promptDraft.length > 8000 ? 'text-danger font-semibold' : 'text-ink-dim'
            }`}
          >
            {promptDraft.length} / 8000
          </span>
        </div>
        <textarea
          id={promptId}
          rows={5}
          value={promptDraft}
          maxLength={8000}
          onChange={(e) => setPromptDraft(e.target.value.slice(0, 8000))}
          onBlur={commitPrompt}
          placeholder="System prompt instructions injected into every model conversation turn..."
          className="w-full rounded-md border border-line bg-raised p-2.5 font-mono text-xs text-ink placeholder:text-ink-dim focus:border-accent focus:outline-none focus:ring-1 focus:ring-accent"
        />
        <p className="mt-1 text-[11px] text-ink-dim">Saves automatically when leaving the field.</p>
      </div>
    </div>
  );
}
