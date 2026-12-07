import { useEffect, useState } from 'react';
import { Input } from '../../components/Input';
import { Select } from '../../components/Select';
import { Switch } from '../../components/Switch';
import type { UiSettings } from '../../protocol/types';

interface GeneralSettingsProps {
  settings: UiSettings;
  onChange: (patch: Partial<UiSettings>) => Promise<boolean> | void;
}

const THEME_OPTIONS = [
  { value: 'dark', label: 'Dark Theme' },
  { value: 'light', label: 'Light Theme' },
];

const LANGUAGE_OPTIONS = [
  { value: 'auto', label: 'Automatic (Detection)' },
  { value: 'en', label: 'English' },
  { value: 'hi', label: 'Hindi (हिंदी)' },
];

const DENSITY_OPTIONS = [
  { value: 'compact', label: 'Compact (Dense & direct)' },
  { value: 'balanced', label: 'Balanced' },
  { value: 'detailed', label: 'Detailed (Exhaustive & deep)' },
];

export function GeneralSettings({ settings, onChange }: GeneralSettingsProps) {
  const [personaDraft, setPersonaDraft] = useState(settings.persona);

  useEffect(() => {
    setPersonaDraft(settings.persona);
  }, [settings.persona]);

  const commitPersona = () => {
    const next = personaDraft.slice(0, 200);
    if (next !== settings.persona) {
      void onChange({ persona: next });
    }
  };

  return (
    <div className="space-y-4">
      <div className="max-w-xs">
        <Select
          label="Theme"
          value={settings.theme}
          options={THEME_OPTIONS}
          onChange={(e) => void onChange({ theme: e.target.value as 'dark' | 'light' })}
        />
        <p className="mt-1 text-[11px] text-ink-dim">Interface visual color scheme.</p>
      </div>

      <div className="max-w-xs">
        <Select
          label="Language"
          value={settings.language}
          options={LANGUAGE_OPTIONS}
          onChange={(e) => void onChange({ language: e.target.value as 'en' | 'hi' | 'auto' })}
        />
      </div>

      <div className="max-w-md">
        <Input
          label="Assistant Persona"
          type="text"
          value={personaDraft}
          onChange={(e) => setPersonaDraft(e.target.value)}
          onBlur={commitPersona}
          onKeyDown={(e) => {
            if (e.key === 'Enter') {
              e.preventDefault();
              commitPersona();
            }
          }}
          placeholder="e.g. NEURIX AI, knowledgeable and calm engineer"
          hint="Custom role descriptor guiding persona style (saves on blur or Enter)."
        />
      </div>

      <div className="max-w-xs">
        <Select
          label="Response Density"
          value={settings.response_density}
          options={DENSITY_OPTIONS}
          onChange={(e) =>
            void onChange({
              response_density: e.target.value as 'compact' | 'balanced' | 'detailed',
            })
          }
        />
      </div>

      <div className="pt-2 border-t border-line">
        <Switch
          checked={settings.local_session_persistence}
          onChange={(checked) => void onChange({ local_session_persistence: checked })}
          label="Local Session Persistence"
        />
        <p className="mt-1 text-[11px] text-ink-dim">
          Persist conversation history on the server and keep unsent message drafts locally in your browser. Disable for ephemeral sessions.
        </p>
      </div>
    </div>
  );
}
