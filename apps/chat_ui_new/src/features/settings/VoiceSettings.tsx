import { useEffect, useId, useState } from 'react';
import { Plus, X } from 'lucide-react';
import { Badge } from '../../components/Badge';
import { Button } from '../../components/Button';
import { Input } from '../../components/Input';
import { Slider } from '../../components/Slider';
import { Switch } from '../../components/Switch';
import { api } from '../../protocol/api';
import type { UiSettings, VoiceCapabilities } from '../../protocol/types';

interface VoiceSettingsProps {
  settings: UiSettings;
  onChange: (patch: Partial<UiSettings>) => Promise<boolean> | void;
}

export function VoiceSettings({ settings, onChange }: VoiceSettingsProps) {
  const voiceListId = useId();
  const [newWakeWord, setNewWakeWord] = useState('');
  const [capabilities, setCapabilities] = useState<VoiceCapabilities | null>(null);
  const [voiceNameDraft, setVoiceNameDraft] = useState(settings.voice_name);
  const [voiceModelDraft, setVoiceModelDraft] = useState(settings.voice_model);

  useEffect(() => {
    setVoiceNameDraft(settings.voice_name);
  }, [settings.voice_name]);

  useEffect(() => {
    setVoiceModelDraft(settings.voice_model);
  }, [settings.voice_model]);

  useEffect(() => {
    let cancelled = false;
    if (typeof api.voiceCapabilities !== 'function') return;
    api
      .voiceCapabilities()
      .then((cap) => {
        if (!cancelled) setCapabilities(cap);
      })
      .catch(() => {
        /* Voice backend optional */
      });
    return () => {
      cancelled = true;
    };
  }, []);

  const handleAddWakeWord = () => {
    const trimmed = newWakeWord.trim().toLowerCase();
    if (trimmed && !settings.wake_words.includes(trimmed)) {
      void onChange({ wake_words: [...settings.wake_words, trimmed] });
      setNewWakeWord('');
    }
  };

  const handleRemoveWakeWord = (word: string) => {
    void onChange({ wake_words: settings.wake_words.filter((w) => w !== word) });
  };

  const commitVoiceName = () => {
    const next = voiceNameDraft.slice(0, 64);
    if (next !== settings.voice_name) void onChange({ voice_name: next });
  };

  const commitVoiceModel = () => {
    const next = voiceModelDraft.slice(0, 128);
    if (next !== settings.voice_model) void onChange({ voice_model: next });
  };

  return (
    <div className="space-y-4">
      {capabilities && (
        <div className="rounded-md border border-line bg-panel px-3 py-2 text-[11px] text-ink-dim">
          Voice server:{' '}
          <span className={capabilities.server_ready ? 'text-ok font-medium' : 'text-warn font-medium'}>
            {capabilities.server_ready ? 'ready' : 'unavailable'}
          </span>
          {capabilities.model ? ` · Default model: ${capabilities.model}` : ''}
        </div>
      )}

      <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
        <Switch
          checked={settings.read_aloud}
          onChange={(checked) => void onChange({ read_aloud: checked })}
          label="Read Aloud"
        />
        <Switch
          checked={settings.auto_listen_on_start}
          onChange={(checked) => void onChange({ auto_listen_on_start: checked })}
          label="Auto Listen on Start"
        />
        <Switch
          checked={settings.wake_word_enabled}
          onChange={(checked) => void onChange({ wake_word_enabled: checked })}
          label="Wake Word Detection"
        />
        <Switch
          checked={settings.jarvis_mode}
          onChange={(checked) => void onChange({ jarvis_mode: checked })}
          label="Jarvis Continuous Mode"
        />
      </div>

      <div>
        <span className="block text-xs font-medium text-ink-dim mb-1.5">Wake Words</span>
        <div className="flex flex-wrap gap-1.5 mb-2">
          {settings.wake_words.map((word) => (
            <Badge key={word} variant="info" size="sm">
              <span className="flex items-center gap-1">
                {word}
                <button
                  type="button"
                  onClick={() => handleRemoveWakeWord(word)}
                  aria-label={`Remove wake word ${word}`}
                  className="hover:text-danger ml-0.5 cursor-pointer rounded focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-accent"
                >
                  <X className="h-3 w-3" />
                </button>
              </span>
            </Badge>
          ))}
        </div>
        <div className="flex gap-2 max-w-sm items-end">
          <Input
            type="text"
            aria-label="New wake word"
            value={newWakeWord}
            onChange={(e) => setNewWakeWord(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === 'Enter') {
                e.preventDefault();
                handleAddWakeWord();
              }
            }}
            placeholder="Add wake word..."
          />
          <Button
            type="button"
            variant="secondary"
            size="sm"
            onClick={handleAddWakeWord}
            leftIcon={<Plus className="h-3.5 w-3.5" />}
          >
            Add
          </Button>
        </div>
      </div>

      <div className="max-w-md">
        <Slider
          label="Follow-up Window (1 - 30 s)"
          min={1}
          max={30}
          step={1}
          value={settings.followup_window_s}
          onChange={(val) =>
            void onChange({ followup_window_s: Math.min(30, Math.max(1, Math.round(val))) })
          }
        />
      </div>

      <div className="max-w-md">
        <Slider
          label="Voice Speed (0.5 - 2.0x)"
          min={0.5}
          max={2}
          step={0.1}
          value={settings.voice_speed}
          onChange={(val) =>
            void onChange({
              voice_speed: Math.min(2, Math.max(0.5, Number(val.toFixed(1)))),
            })
          }
        />
      </div>

      <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
        <Input
          label="Voice Name (max 64 chars)"
          type="text"
          maxLength={64}
          list={capabilities?.voices?.length ? voiceListId : undefined}
          value={voiceNameDraft}
          placeholder={
            capabilities?.voices?.[0] ? `Server default (${capabilities.voices[0]})` : 'Server default (Aoede)'
          }
          hint="Leave blank to use the server default voice."
          onChange={(e) => setVoiceNameDraft(e.target.value.slice(0, 64))}
          onBlur={commitVoiceName}
          onKeyDown={(e) => {
            if (e.key === 'Enter') {
              e.preventDefault();
              commitVoiceName();
            }
          }}
        />
        {capabilities?.voices && capabilities.voices.length > 0 && (
          <datalist id={voiceListId}>
            {capabilities.voices.map((v) => (
              <option key={v} value={v} />
            ))}
          </datalist>
        )}
        <Input
          label="Voice Model (max 128 chars)"
          type="text"
          maxLength={128}
          value={voiceModelDraft}
          placeholder={capabilities?.model ? `Server default (${capabilities.model})` : 'Server default'}
          hint="Leave blank to use the server default live model."
          onChange={(e) => setVoiceModelDraft(e.target.value.slice(0, 128))}
          onBlur={commitVoiceModel}
          onKeyDown={(e) => {
            if (e.key === 'Enter') {
              e.preventDefault();
              commitVoiceModel();
            }
          }}
        />
      </div>
    </div>
  );
}
