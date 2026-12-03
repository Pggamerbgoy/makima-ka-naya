import { useState } from 'react';
import { Plug, Puzzle, Wrench } from 'lucide-react';
import { Tabs, type TabItem } from '../../components/Tabs';
import { ConnectorsTab } from './ConnectorsTab';
import { PluginsTab } from './PluginsTab';
import { ToolsTab } from './ToolsTab';

type ExtensionsTab = 'connectors' | 'tools' | 'plugins';

const TABS: Array<TabItem & { id: ExtensionsTab }> = [
  { id: 'connectors', label: 'Connectors', icon: <Plug className="h-4 w-4" /> },
  { id: 'tools', label: 'Tools', icon: <Wrench className="h-4 w-4" /> },
  { id: 'plugins', label: 'Plugins', icon: <Puzzle className="h-4 w-4" /> },
];

export function ExtensionsView() {
  const [activeTab, setActiveTab] = useState<ExtensionsTab>('connectors');

  return (
    <div className="flex h-full min-h-0 flex-col bg-canvas p-4 md:p-6">
      <div className="mb-4 flex flex-wrap items-center justify-between gap-3 border-b border-line pb-3">
        <div>
          <h1 className="flex items-center gap-2 text-xl font-bold text-ink">
            <Puzzle className="h-5 w-5 text-accent" />
            Extensions & Integrations
          </h1>
          <p className="text-xs text-ink-dim">
            Manage external connectors, agent execution tools, and discoverable plugin extensions.
          </p>
        </div>
      </div>

      <Tabs
        tabs={TABS}
        activeTab={activeTab}
        onChange={(id) => setActiveTab(id as ExtensionsTab)}
        ariaLabel="Extensions sections"
        className="mb-4"
      />

      <div className="min-h-0 flex-1 overflow-auto">
        {activeTab === 'connectors' && <ConnectorsTab />}
        {activeTab === 'tools' && <ToolsTab />}
        {activeTab === 'plugins' && <PluginsTab />}
      </div>
    </div>
  );
}
