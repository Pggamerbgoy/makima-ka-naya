import { Download } from 'lucide-react';
import { Badge } from '../../components/Badge';
import { Button } from '../../components/Button';
import type { PluginCatalogItem } from '../../protocol/types';

interface PluginCatalogSectionProps {
  catalog: PluginCatalogItem[];
  installedIds: Set<string>;
  actionPendingId: string | null;
  onInstall: (item: PluginCatalogItem) => void;
}

export function PluginCatalogSection({
  catalog,
  installedIds,
  actionPendingId,
  onInstall,
}: PluginCatalogSectionProps) {
  if (catalog.length === 0) return null;

  return (
    <div className="pt-4 border-t border-line">
      <h2 className="text-sm font-semibold text-ink mb-3">Available Catalog</h2>
      <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-3">
        {catalog.map((item) => {
          const isInstalled = installedIds.has(item.id);
          const isPending = actionPendingId === item.id;
          return (
            <div
              key={item.id}
              className="flex flex-col justify-between rounded-lg border border-line bg-panel p-3.5 shadow-sm"
            >
              <div>
                <div className="flex items-center justify-between mb-2">
                  <span className="font-semibold text-xs text-ink">{item.name}</span>
                  <Badge variant="default" size="sm">
                    {item.category || item.kind}
                  </Badge>
                </div>
                <p className="text-[11px] text-ink-dim line-clamp-2 mb-2">{item.description}</p>
              </div>
              <div className="mt-3 flex items-center justify-between border-t border-line/60 pt-2 text-xs">
                <span className="text-[10px] text-ink-faint font-mono">{item.auth_type}</span>
                <Button
                  variant={isInstalled ? 'secondary' : 'primary'}
                  size="sm"
                  disabled={isInstalled || isPending}
                  loading={isPending}
                  onClick={() => onInstall(item)}
                  leftIcon={isInstalled ? undefined : <Download className="h-3 w-3" />}
                >
                  {isInstalled ? 'Installed' : 'Install'}
                </Button>
              </div>
            </div>
          );
        })}
      </div>
    </div>
  );
}
