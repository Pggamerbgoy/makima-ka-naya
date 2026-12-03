import { useEffect, useState } from 'react';
import { Check, Cpu, Globe, Settings as SettingsIcon, Sliders, Volume2 } from 'lucide-react';
import { ErrorState } from '../../components/ErrorState';
import { Tabs, type TabItem } from '../../components/Tabs';
import { useSettings } from '../../state/settings';
import { AdvancedSettings } from './AdvancedSettings';
import { GeneralSettings } from './GeneralSettings';
import { ModelSettings } from './ModelSettings';
import { VoiceSettings } from './VoiceSettings';

type SettingsTab = 'general' | 'model' | 'voice' | 'advanced';

const TABS: Array<TabItem & { id: SettingsTab }> = [
  { id: 'general', label: 'General', icon: <Globe className="h-4 w-4" /> },
  { id: 'model', label: 'Model', icon: <Cpu className="h-4 w-4" /> },
  { id: 'voice', label: 'Voice', icon: <Volume2 className="h-4 w-4" /> },
  { id: 'advanced', label: 'Advanced', icon: <Sliders className="h-4 w-4" /> },
];

export function SettingsView() {
  const {
    settings,
    loaded,
    loading,
    saving,
    lastSaved,
    error,
    loadSettings,
    updateSettings,
    resetSettings,
  } = useSettings();
  const [activeTab, setActiveTab] = useState<SettingsTab>('general');

  useEffect(() => {
    void loadSettings();
  }, [loadSettings]);

  return (
    <div className="flex h-full min-h-0 flex-col bg-canvas p-4 md:p-6">
      <div className="mx-auto flex h-full min-h-0 w-full max-w-5xl flex-col">
      <div className="mb-4 flex flex-wrap items-center justify-between gap-3 border-b border-line pb-3">
        <div>
          <h1 className="flex items-center gap-2 text-xl font-bold text-ink">
            <SettingsIcon className="h-5 w-5 text-accent" />
            System Settings
          </h1>
          <p className="text-xs text-ink-dim">
            Manage persona parameters, execution models, voice synthesis, and communication endpoints.
          </p>
        </div>

        <div aria-live="polite" className="flex items-center gap-2 text-xs">
          {saving && (
            <span className="flex items-center gap-1.5 text-accent font-medium">
              <span className="h-2.5 w-2.5 animate-spin rounded-full border-2 border-line border-t-accent" />
              Saving...
            </span>
          )}
          {!saving && lastSaved && !error && (
            <span className="flex items-center gap-1 text-ok">
              <Check className="h-3.5 w-3.5" />
              Saved
            </span>
          )}
          {error && loaded && (
            <span role="alert" className="text-danger font-medium">
              {error}
            </span>
          )}
        </div>
      </div>

      <Tabs
        tabs={TABS}
        activeTab={activeTab}
        onChange={(id) => setActiveTab(id as SettingsTab)}
        ariaLabel="Settings sections"
        className="mb-4"
      />

      <div className="mx-auto min-h-0 w-full max-w-2xl flex-1 overflow-auto">
        {loading ? (
          <div className="flex items-center gap-2 py-8 text-xs text-ink-dim">
            <div className="h-4 w-4 animate-spin rounded-full border-2 border-line border-t-accent" />
            Loading configuration...
          </div>
        ) : !loaded && error ? (
          <ErrorState
            title="Failed to load settings"
            message={error}
            onRetry={() => void loadSettings()}
          />
        ) : (
          <>
            {activeTab === 'general' && (
              <GeneralSettings settings={settings} onChange={updateSettings} />
            )}
            {activeTab === 'model' && (
              <ModelSettings settings={settings} onChange={updateSettings} />
            )}
            {activeTab === 'voice' && (
              <VoiceSettings settings={settings} onChange={updateSettings} />
            )}
            {activeTab === 'advanced' && (
              <AdvancedSettings
                settings={settings}
                onChange={updateSettings}
                onReset={resetSettings}
              />
            )}
          </>
        )}
      </div>
      </div>
    </div>
  );
}
