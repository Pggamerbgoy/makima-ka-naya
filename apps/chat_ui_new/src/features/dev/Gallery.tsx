/**
 * Dev Gallery — renders all Phase 1 foundation components in all states.
 * Spec: UI_SPEC.md 4.5, 12 (Phase 1).
 * Wired strictly behind `?dev` query param in App.tsx.
 */
import { useState } from 'react';
import {
  Bell,
  Code,
  Folder,
  MessageSquare,
  Search,
  Settings,
  Trash2,
  User,
} from 'lucide-react';
import { Button } from '../../components/Button';
import { IconButton } from '../../components/IconButton';
import { Input } from '../../components/Input';
import { Textarea } from '../../components/Textarea';
import { Select } from '../../components/Select';
import { Switch } from '../../components/Switch';
import { Slider } from '../../components/Slider';
import { Tabs } from '../../components/Tabs';
import { Dialog, DialogFooter } from '../../components/Dialog';
import { Drawer } from '../../components/Drawer';
import { Menu } from '../../components/Menu';
import { Tooltip } from '../../components/Tooltip';
import { toast } from '../../components/toast';
import { Toaster } from '../../components/Toaster';
import { Badge } from '../../components/Badge';
import { Skeleton, SkeletonText } from '../../components/Skeleton';
import { EmptyState } from '../../components/EmptyState';
import { ErrorState } from '../../components/ErrorState';
import { CodeBlock } from '../../components/CodeBlock';
import { Markdown } from '../../components/Markdown';
import { RelativeTime } from '../../components/RelativeTime';
import { Kbd } from '../../components/Kbd';
import { ErrorBoundary } from '../../components/ErrorBoundary';

export function Gallery() {
  const [dialogOpen, setDialogOpen] = useState(false);
  const [drawerOpen, setDrawerOpen] = useState(false);
  const [drawerSide, setDrawerSide] = useState<'left' | 'right'>('right');
  const [switchChecked, setSwitchChecked] = useState(false);
  const [sliderVal, setSliderVal] = useState(50);
  const [activeTab, setActiveTab] = useState('one');
  const [selectVal, setSelectVal] = useState('opt1');
  const [inputVal, setInputVal] = useState('');
  const [textareaVal, setTextareaVal] = useState('');

  const menuItems = [
    { id: 'profile', label: 'View Profile', icon: User, onClick: () => toast.show('Profile clicked') },
    { id: 'settings', label: 'Preferences', icon: Settings, onClick: () => toast.show('Preferences clicked') },
    { id: 'sep1', label: '', separator: true, onClick: () => {} },
    { id: 'disabled', label: 'Disabled Item', icon: Code, disabled: true, onClick: () => {} },
    { id: 'delete', label: 'Delete Thread', icon: Trash2, onClick: () => toast.error('Deleted item') },
  ];

  return (
    <div className="min-h-screen bg-canvas p-6 max-w-6xl mx-auto space-y-10 text-ink">
      <Toaster />

      <header className="border-b border-line pb-4 flex items-center justify-between">
        <div>
          <h1 className="text-xl font-bold">NEURIX AI UI Dev Gallery</h1>
          <p className="text-xs text-ink-dim mt-1">
            Foundation components showcase across all states. View at{' '}
            <code className="text-accent font-mono">?dev</code>.
          </p>
        </div>
        <div className="flex gap-2">
          <Badge variant="ok">Phase 1</Badge>
          <Badge variant="info">WCAG AA Ready</Badge>
        </div>
      </header>

      {/* Buttons & IconButtons */}
      <section className="space-y-4">
        <h2 className="text-sm font-semibold uppercase tracking-wider text-ink-faint">
          Buttons & IconButtons
        </h2>
        <div className="flex flex-wrap items-center gap-3">
          <Button variant="primary">Primary</Button>
          <Button variant="secondary">Secondary</Button>
          <Button variant="ghost">Ghost</Button>
          <Button variant="danger">Danger</Button>
          <Button variant="primary" size="sm">Small</Button>
          <Button variant="secondary" loading>Loading</Button>
          <Button variant="secondary" disabled>Disabled</Button>
        </div>
        <div className="flex items-center gap-3 pt-2">
          <IconButton label="Notifications"><Bell size={16} /></IconButton>
          <IconButton label="Search active" active><Search size={16} /></IconButton>
          <IconButton label="Disabled" disabled><Settings size={16} /></IconButton>
        </div>
      </section>

      {/* Form Controls */}
      <section className="space-y-4">
        <h2 className="text-sm font-semibold uppercase tracking-wider text-ink-faint">
          Form Controls
        </h2>
        <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
          <Input
            label="Chat Model"
            placeholder="e.g. gemini-2.5-flash"
            value={inputVal}
            onChange={(e) => setInputVal(e.target.value)}
            hint="Enter provider or model identifier"
          />
          <Input
            label="API Key"
            value="invalid-key-sample"
            error="Key verification failed"
            readOnly
          />
          <Select
            label="Environment"
            value={selectVal}
            onChange={(e) => setSelectVal(e.target.value)}
            options={[
              { value: 'opt1', label: 'Local Development (127.0.0.1:8000)' },
              { value: 'opt2', label: 'Staging Gateway' },
              { value: 'opt3', label: 'Production Mesh' },
            ]}
          />
          <div className="space-y-2">
            <label className="text-xs font-medium text-ink-dim block">Toggles & Switches</label>
            <div className="flex items-center gap-6 pt-1">
              <Switch
                label="Stream Responses"
                checked={switchChecked}
                onChange={setSwitchChecked}
              />
              <Switch
                label="Disabled Feature"
                checked={false}
                onChange={() => {}}
                disabled
              />
            </div>
          </div>
        </div>

        <Textarea
          label="System Prompt (Autosizing)"
          placeholder="Type multiple lines to test auto-resize..."
          value={textareaVal}
          onChange={(e) => setTextareaVal(e.target.value)}
          hint="Grows up to 10 rows automatically"
        />

        <div className="max-w-md pt-2">
          <Slider
            label="Sampling Temperature"
            min={0}
            max={2}
            step={0.1}
            value={sliderVal}
            onChange={setSliderVal}
          />
        </div>
      </section>

      {/* Navigation, Tabs & Menus */}
      <section className="space-y-4">
        <h2 className="text-sm font-semibold uppercase tracking-wider text-ink-faint">
          Tabs, Menus & Tooltips
        </h2>
        <div className="space-y-3">
          <Tabs
            tabs={[
              { id: 'one', label: 'Chat Logs' },
              { id: 'two', label: 'Trace Steps' },
              { id: 'three', label: 'Artifacts' },
            ]}
            activeTab={activeTab}
            onChange={setActiveTab}
          />
          <p className="text-xs text-ink-dim">Active tab: {activeTab}</p>
        </div>

        <div className="flex flex-wrap items-center gap-6 pt-2">
          <Menu
            trigger={<Button variant="secondary">Actions Menu</Button>}
            items={menuItems}
          />
          <Tooltip content="Prompt execution context inspector" side="top">
            <Button variant="ghost">Hover for Tooltip (Top)</Button>
          </Tooltip>
          <Tooltip content="Keyboard navigation supported" side="right">
            <span className="text-xs text-ink-dim cursor-help underline decoration-dotted">
              Hover Tooltip (Right)
            </span>
          </Tooltip>
        </div>
      </section>

      {/* Dialogs & Drawers */}
      <section className="space-y-4">
        <h2 className="text-sm font-semibold uppercase tracking-wider text-ink-faint">
          Dialogs & Drawers
        </h2>
        <div className="flex items-center gap-3">
          <Button variant="secondary" onClick={() => setDialogOpen(true)}>
            Open Test Dialog
          </Button>
          <Button
            variant="secondary"
            onClick={() => {
              setDrawerSide('left');
              setDrawerOpen(true);
            }}
          >
            Open Left Drawer
          </Button>
          <Button
            variant="secondary"
            onClick={() => {
              setDrawerSide('right');
              setDrawerOpen(true);
            }}
          >
            Open Right Drawer
          </Button>
        </div>

        <Dialog
          open={dialogOpen}
          onClose={() => setDialogOpen(false)}
          title="Confirm Conversation Reset"
          description="Are you sure you want to clear current memory and scratch files?"
        >
          <p className="text-xs text-ink-dim mb-4">
            This action cannot be undone. All active run states will be terminated immediately.
          </p>
          <DialogFooter>
            <Button variant="ghost" onClick={() => setDialogOpen(false)}>
              Cancel
            </Button>
            <Button
              variant="danger"
              onClick={() => {
                setDialogOpen(false);
                toast.ok('Session state cleared successfully');
              }}
            >
              Reset Session
            </Button>
          </DialogFooter>
        </Dialog>

        <Drawer
          open={drawerOpen}
          onClose={() => setDrawerOpen(false)}
          side={drawerSide}
          title={`${drawerSide.toUpperCase()} Drawer Panel`}
        >
          <div className="space-y-3 text-xs text-ink-dim">
            <p>Drawer panels render overlay sheets with focus trap and escape key handler.</p>
            <div className="p-3 bg-raised rounded border border-line">
              <span className="font-semibold text-ink">Active Session ID:</span>
              <p className="font-mono mt-1 text-ink-faint">sess_01HZX87K9Q</p>
            </div>
            <Button size="sm" variant="secondary" onClick={() => setDrawerOpen(false)}>
              Close Panel
            </Button>
          </div>
        </Drawer>
      </section>

      {/* Toasts */}
      <section className="space-y-4">
        <h2 className="text-sm font-semibold uppercase tracking-wider text-ink-faint">
          Toast Notification System
        </h2>
        <div className="flex flex-wrap items-center gap-3">
          <Button variant="secondary" size="sm" onClick={() => toast.show('Standard information message')}>
            Default Toast
          </Button>
          <Button variant="secondary" size="sm" onClick={() => toast.ok('Artifact rendered and compiled!')}>
            Success Toast
          </Button>
          <Button variant="secondary" size="sm" onClick={() => toast.warn('Approaching memory limit (85%)')}>
            Warning Toast
          </Button>
          <Button variant="danger" size="sm" onClick={() => toast.error('WebSocket connection dropped!')}>
            Error Toast (Persistent)
          </Button>
        </div>
      </section>

      {/* Badges, Skeletons, Kbd */}
      <section className="space-y-4">
        <h2 className="text-sm font-semibold uppercase tracking-wider text-ink-faint">
          Badges, Skeletons, Kbd & Time
        </h2>
        <div className="flex flex-wrap items-center gap-3">
          <Badge variant="default">Default</Badge>
          <Badge variant="ok">Ready</Badge>
          <Badge variant="warn">Pending</Badge>
          <Badge variant="danger">Failed</Badge>
          <Badge variant="info">Streaming</Badge>
          <Badge variant="ok" size="md">Large Badge</Badge>
        </div>

        <div className="flex items-center gap-3 text-xs">
          <span>Shortcuts:</span>
          <Kbd>Ctrl</Kbd> + <Kbd>K</Kbd> (Search)
          <Kbd>Shift</Kbd> + <Kbd>Enter</Kbd> (New line)
          <Kbd>Esc</Kbd> (Close)
        </div>

        <div className="space-y-2 max-w-sm pt-2">
          <p className="text-xs text-ink-dim">Loading Skeleton Example:</p>
          <SkeletonText lines={3} />
          <Skeleton height="32px" className="mt-2" />
        </div>

        <div className="text-xs text-ink-dim pt-2">
          <span>Relative Time (updates every 60s): </span>
          <RelativeTime date={new Date(Date.now() - 180000)} className="text-ink font-medium" />
        </div>
      </section>

      {/* CodeBlock & Markdown */}
      <section className="space-y-4">
        <h2 className="text-sm font-semibold uppercase tracking-wider text-ink-faint">
          CodeBlock & Markdown
        </h2>
        <CodeBlock
          language="typescript"
          code={`// NEURIX AI Typed WebSocket Dispatch\nexport function sendFrame(frame: UserMessageFrame) {\n  ws.send(JSON.stringify({ ...frame, session_id: activeSessionId }));\n}`}
        />
        <div className="p-3 bg-panel border border-line rounded-md">
          <Markdown content="NEURIX AI agent core initialized. Safety guards verified with zero dangerouslySetInnerHTML usage." />
        </div>
      </section>

      {/* Empty & Error States */}
      <section className="space-y-4">
        <h2 className="text-sm font-semibold uppercase tracking-wider text-ink-faint">
          Empty & Error States
        </h2>
        <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
          <div className="border border-line rounded-md bg-panel">
            <EmptyState
              title="No Artifacts Generated Yet"
              description="Ask the assistant to write a document, script, or diagram."
              icon={Folder}
              action={<Button variant="secondary" size="sm">Create First Artifact</Button>}
            />
          </div>
          <div className="border border-line rounded-md bg-panel">
            <ErrorState
              title="Failed to Load Diagnostic Metrics"
              message="Network timeout while connecting to /api/diagnostics endpoint."
              onRetry={() => toast.ok('Retried diagnostic fetch')}
            />
          </div>
        </div>
      </section>

      {/* ErrorBoundary Demo */}
      <section className="space-y-2 pb-10">
        <h2 className="text-sm font-semibold uppercase tracking-wider text-ink-faint">
          ErrorBoundary Protection
        </h2>
        <ErrorBoundary>
          <div className="p-3 bg-panel border border-line rounded-md text-xs text-ok flex items-center gap-2">
            <MessageSquare size={14} />
            <span>Boundary active: child tree is protected against fatal render crashes.</span>
          </div>
        </ErrorBoundary>
      </section>
    </div>
  );
}
