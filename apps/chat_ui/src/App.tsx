import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  Activity,
  AlertCircle,
  Archive,
  ArrowDown,
  ArrowUpRight,
  Bookmark,
  Brain,
  Check,
  Command,
  Cpu,
  Download,
  Eye,
  FileText,
  Gauge,
  History,
  Info,
  Layers,
  Menu,
  MessageSquare,
  Mic,
  Moon,
  Paperclip,
  Plug,
  Plus,
  Puzzle,
  Search,
  Send,
  Settings,
  Shuffle,
  Sparkles,
  Square,
  Sun,
  Terminal,
  Trash2,
  UploadCloud,
  X,
  PanelLeft,
  PanelLeftOpen,
  PanelRight,
} from 'lucide-react';
import { api, userFacingError } from './api';
import { detectArtifacts, normalizeArtifact } from './artifacts';
import { ChatMessage, type ChatMessageData } from './components/ChatMessage';
import { ModelPicker } from './components/ModelPicker';
import { PluginsModal } from './components/PluginsModal';
import { SettingsModal } from './components/SettingsModal';
import { Button, StatusBadge } from './components/ui';
import { VoiceControl } from './components/VoiceControl';
import {
  ArtifactWorkspace,
  CanvasPanel,
  FullscreenArtifact,
  TelemetryWorkspace,
} from './components/WorkspacePanels';
import { useMakimaSocket, type ConnectionState } from './hooks/useMakimaSocket';
import { clearSession, generateChatTitle, loadSession as loadPersistedSession, saveSession } from './session';
import type {
  Artifact,
  Backend,
  Connector,
  ExecutionStep,
  SessionSummary,
  StreamEvent,
  SystemStatus,
  ToolInfo,
  UiSettings,
} from './types';
import { DEFAULT_SETTINGS } from './types';
import { launchConfetti } from './utils/confetti';
import { playChime, playWhoosh } from './utils/soundEffects';
import './index.css';

const MAKIMA_QUIPS = [
  'All concurrent agents nominal.',
  'Pareto router calibrated cleanly.',
  'Zero telemetry anomalies detected.',
  'Canvas workspace ready for live edits.',
  'Local execution runtime standing by.',
];

const SURPRISE_PROMPTS = [
  'Design an interactive ASCII cyberpunk city simulator in Python.',
  'Render a Mermaid sequence diagram of distributed Raft consensus.',
  'Write a high-performance cellular automaton simulation with explanation.',
  'Create a comparison table and chart of frontier inference latency.',
  'Plan a micro-service architecture for real-time WebSocket telemetry.',
];

export type ChatAttachment = {
  id: string;
  name: string;
  mimeType: string;
  size: number;
  textPreview?: string;
};

type Message = {
  id: string;
  role: 'user' | 'assistant';
  content: string;
  attachments?: ChatAttachment[];
  artifacts?: Artifact[];
  pending?: boolean;
  error?: string;
  createdAt?: number;
  suggestions?: string[];
  steps?: ExecutionStep[];
  currentStage?: string;
};

type Tab = 'models' | 'general' | 'connectors' | 'voice' | 'developer' | 'tools';
type View = 'chat' | 'artifacts' | 'telemetry';

const uid = () => `${Date.now()}_${Math.random().toString(16).slice(2)}`;
function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}
const MAX_ATTACHMENTS = 5;
const MAX_FILE_BYTES = 8 * 1024 * 1024;
const MAX_TEXT_PREVIEW = 120_000;
const TEXT_FILE_EXTENSIONS = new Set([
  '.txt',
  '.md',
  '.markdown',
  '.json',
  '.csv',
  '.tsv',
  '.xml',
  '.yaml',
  '.yml',
  '.log',
  '.py',
  '.js',
  '.jsx',
  '.ts',
  '.tsx',
  '.html',
  '.css',
  '.scss',
  '.sql',
  '.toml',
  '.ini',
  '.env',
]);

const DEMO_IMAGE_URL =
  'data:image/svg+xml,%3Csvg xmlns=%22http://www.w3.org/2000/svg%22 width=%22640%22 height=%22320%22 viewBox=%220 0 640 320%22%3E%3Cdefs%3E%3ClinearGradient id=%22g%22 x1=%220%22 y1=%220%22 x2=%221%22 y2=%221%22%3E%3Cstop stop-color=%22%230369A1%22/%3E%3Cstop offset=%221%22 stop-color=%22%2338BDF8%22/%3E%3C/linearGradient%3E%3C/defs%3E%3Crect width=%22640%22 height=%22320%22 rx=%2216%22 fill=%22%230B0E14%22/%3E%3Cpath d=%22M0 80 H640 M0 160 H640 M0 240 H640 M160 0 V320 M320 0 V320 M480 0 V320%22 stroke=%22%231E2736%22 stroke-width=%221%22/%3E%3Ccircle cx=%22490%22 cy=%22110%22 r=%2295%22 fill=%22url(%23g)%22 opacity=%22.28%22/%3E%3Crect x=%2236%22 y=%22116%22 width=%224%22 height=%2288%22 rx=%222%22 fill=%22%2338BDF8%22/%3E%3Ctext x=%2256%22 y=%22156%22 fill=%22%23EFF3F8%22 font-size=%2230%22 font-family=%22sans-serif%22 font-weight=%22600%22%3EMakima Workbench%3C/text%3E%3Ctext x=%2256%22 y=%22190%22 fill=%22%239AA8BE%22 font-size=%2215%22 font-family=%22monospace%22%3ESwiss Instrument Render Preview%3C/text%3E%3C/svg%3E';

const DEMO_MESSAGES: Message[] = [
  {
    id: 'demo-user',
    role: 'user',
    content: 'Show how text, code, diagrams, tables, charts, images and video render in Makima.',
    createdAt: Date.now(),
  },
  {
    id: 'demo-text',
    role: 'assistant',
    content:
      '## Editorial Dialogue Stream\nMakima formats structured analysis with clear headings, lists, and `inline monospace` identifiers.\n\n- Scannable 72ch column measure\n- Interactive Canvas split editing\n- Per-message copy, raw markdown, export, and bookmarking',
    createdAt: Date.now(),
  },
  {
    id: 'demo-code',
    role: 'assistant',
    content: 'Here is a Python code artifact ready for Canvas:',
    artifacts: [
      {
        id: 'demo-code-artifact',
        kind: 'code',
        title: 'Python example',
        language: 'python',
        content: 'def greet(name: str) -> str:\n    return f"Hello, {name}!"\n\nprint(greet("Makima"))',
      },
    ],
    createdAt: Date.now(),
  },
  {
    id: 'demo-diagram',
    role: 'assistant',
    content: 'Mermaid diagrams render dynamically in dark or light mode with Preview and Source toggle.',
    artifacts: [
      {
        id: 'demo-diagram-artifact',
        kind: 'diagram',
        title: 'Message rendering flow',
        content:
          'flowchart LR\n  U[User prompt] --> M[Makima] --> A[Artifact card]\n  A --> T[Table]\n  A --> D[Diagram]\n  A --> C[Canvas]',
      },
    ],
    createdAt: Date.now(),
  },
  {
    id: 'demo-data',
    role: 'assistant',
    content: 'Structured results display as sortable tables and SVG data plots with accessible value strips.',
    artifacts: [
      {
        id: 'demo-table-artifact',
        kind: 'table',
        title: 'Response formats',
        data: {
          headers: ['Format', 'Renderer', 'Status'],
          rows: [
            ['Markdown', 'Editorial stream', 'Ready'],
            ['Mermaid', 'Diagram card', 'Ready'],
            ['Image', 'Media card', 'Ready'],
            ['Video', 'Media card', 'Ready'],
          ],
        },
      },
      {
        id: 'demo-chart-artifact',
        kind: 'chart',
        title: 'Example usage',
        data: { labels: ['Text', 'Code', 'Diagram', 'Media'], values: [92, 78, 64, 51], type: 'bar' },
      },
    ],
    createdAt: Date.now(),
  },
  {
    id: 'demo-media',
    role: 'assistant',
    content: 'Media artifacts render inside sandboxed containers with explicit safety checks.',
    artifacts: [
      {
        id: 'demo-image-artifact',
        kind: 'image',
        title: 'Self-contained blueprint preview',
        url: DEMO_IMAGE_URL,
        metadata: { alt: 'Makima workbench SVG preview' },
      },
      {
        id: 'demo-video-artifact',
        kind: 'video',
        title: 'Video player preview',
        url: 'https://interactive-examples.mdn.mozilla.net/media/cc0-videos/flower.mp4',
      },
    ],
    createdAt: Date.now(),
  },
];

function isTextAttachment(file: File) {
  const extension = file.name.slice(file.name.lastIndexOf('.')).toLowerCase();
  return (
    file.type.startsWith('text/') ||
    TEXT_FILE_EXTENSIONS.has(extension) ||
    file.type === 'application/json'
  );
}

function connectionLabel(state: ConnectionState) {
  if (state === 'connected') return 'Live';
  if (state === 'connecting') return 'Connecting';
  if (state === 'reconnecting') return 'Reconnecting';
  if (state === 'offline') return 'Offline';
  return 'Starting';
}

function MakimaMark() {
  return (
    <svg width="20" height="20" viewBox="0 0 24 24" fill="none" aria-hidden="true">
      <rect x="2.5" y="2.5" width="19" height="19" rx="4" stroke="currentColor" strokeWidth="1.75" />
      <path d="M7 16V8L12 13L17 8V16" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  );
}

function App() {
  const isOverlay = useMemo(() => {
    const val = new URLSearchParams(window.location.search).get('overlay');
    return val === 'true' || val === '1';
  }, []);

  const restored = useMemo(() => {
    const session = loadPersistedSession<Message>();
    const cleanedMessages = (session.messages ?? []).map((m) =>
      m.role === 'assistant' && m.pending
        ? {
            ...m,
            pending: false,
            error: m.error || 'Generation was interrupted (server closed or reloaded).',
          }
        : m,
    );
    return { ...session, messages: cleanedMessages };
  }, []);

  const [settings, setSettings] = useState<UiSettings>(() => {
    let localTheme: 'dark' | 'light' | null = null;
    try {
      const stored = localStorage.getItem('makima.theme');
      if (stored === 'light' || stored === 'dark') localTheme = stored;
    } catch {
      // ignore
    }
    const initial = {
      ...DEFAULT_SETTINGS,
      ...(restored.settings ?? {}),
      ...(localTheme ? { theme: localTheme } : {}),
    };
    try {
      document.documentElement.setAttribute('data-theme', initial.theme);
      document.documentElement.dataset.theme = initial.theme;
    } catch {
      // ignore
    }
    return initial;
  });
  const [backends, setBackends] = useState<Backend[]>([]);
  const [connectors, setConnectors] = useState<Connector[]>([]);
  const [tools, setTools] = useState<ToolInfo[]>([]);
  const [status, setStatus] = useState<SystemStatus | null>(null);
  const [apiError, setApiError] = useState('');
  const [telemetry, setTelemetry] = useState<Array<Record<string, unknown>>>([]);
  const [messages, setMessages] = useState<Message[]>(() =>
    new URLSearchParams(window.location.search).has('demo') ? DEMO_MESSAGES : restored.messages,
  );
  const [draft, setDraft] = useState('');
  const [attachments, setAttachments] = useState<ChatAttachment[]>([]);
  const [dropActive, setDropActive] = useState(false);
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [pluginsOpen, setPluginsOpen] = useState(false);
  const [tab, setTab] = useState<Tab>('models');
  const [view, setView] = useState<View>('chat');
  const [canvas, setCanvas] = useState<Artifact | null>(null);
  const [fullscreen, setFullscreen] = useState<Artifact | null>(null);
  const [events, setEvents] = useState<StreamEvent[]>([]);
  const [sessionName, setSessionName] = useState('New session');
  const [toast, setToast] = useState<{
    message: string;
    tone: 'success' | 'error' | 'info';
  } | null>(null);
  const [copiedMessage, setCopiedMessage] = useState<string | null>(null);
  const [sessions, setSessions] = useState<SessionSummary[]>([]);
  const [sessionSearch, setSessionSearch] = useState('');
  const [sessionFilterPinned, setSessionFilterPinned] = useState(false);
  const [sessionDrawerOpen, setSessionDrawerOpen] = useState(false);
  const [sidebarCollapsed, setSidebarCollapsed] = useState(() => {
    try {
      return localStorage.getItem('makima.sidebar_collapsed') === 'true';
    } catch {
      return false;
    }
  });

  useEffect(() => {
    try {
      localStorage.setItem('makima.sidebar_collapsed', String(sidebarCollapsed));
    } catch {
      // ignore
    }
  }, [sidebarCollapsed]);
  const [mobileMenuOpen, setMobileMenuOpen] = useState(false);
  const [currentSessionId, setCurrentSessionId] = useState(
    () => localStorage.getItem('makima.current_session') || '',
  );
  const [brandQuip, setBrandQuip] = useState<string | null>(null);
  const [showScrollBottom, setShowScrollBottom] = useState(false);

  const eventsBufferRef = useRef<StreamEvent[]>([]);
  const eventsFlushTimerRef = useRef<number | null>(null);
  const settingsOpenRef = useRef(settingsOpen);
  const pluginsOpenRef = useRef(pluginsOpen);
  const sessionDrawerOpenRef = useRef(sessionDrawerOpen);
  const fullscreenRef = useRef(fullscreen);
  const scrollRafRef = useRef<number | null>(null);
  const chunkBufferRef = useRef<Record<string, string>>({});
  const chunkRafRef = useRef<number | null>(null);
  const toastTimerRef = useRef<number | null>(null);
  const brandQuipTimerRef = useRef<number | null>(null);
  const copyTimerRef = useRef<number | null>(null);
  const brandClicksRef = useRef<{ count: number; lastTime: number }>({ count: 0, lastTime: 0 });

  const chatScrollRef = useRef<HTMLDivElement>(null);
  const input = useRef<HTMLTextAreaElement>(null);
  const fileInput = useRef<HTMLInputElement>(null);
  const sessionSearchInputRef = useRef<HTMLInputElement>(null);
  const lastSettingsRef = useRef(settings);
  const messagesRef = useRef(messages);

  useEffect(() => {
    messagesRef.current = messages;
  }, [messages]);
  useEffect(() => {
    settingsOpenRef.current = settingsOpen;
    if (settingsOpen) {
      setEvents(eventsBufferRef.current);
    }
  }, [settingsOpen]);
  useEffect(() => {
    pluginsOpenRef.current = pluginsOpen;
  }, [pluginsOpen]);
  useEffect(() => {
    sessionDrawerOpenRef.current = sessionDrawerOpen;
  }, [sessionDrawerOpen]);
  useEffect(() => {
    fullscreenRef.current = fullscreen;
  }, [fullscreen]);

  useEffect(() => {
    return () => {
      if (scrollRafRef.current !== null) window.cancelAnimationFrame(scrollRafRef.current);
      if (chunkRafRef.current !== null) window.cancelAnimationFrame(chunkRafRef.current);
      if (eventsFlushTimerRef.current !== null) window.clearTimeout(eventsFlushTimerRef.current);
      if (toastTimerRef.current !== null) window.clearTimeout(toastTimerRef.current);
      if (brandQuipTimerRef.current !== null) window.clearTimeout(brandQuipTimerRef.current);
      if (copyTimerRef.current !== null) window.clearTimeout(copyTimerRef.current);
    };
  }, []);

  const notify = useCallback(
    (message: string, tone: 'success' | 'error' | 'info' = 'info') => {
      setToast({ message, tone });
      if (toastTimerRef.current !== null) window.clearTimeout(toastTimerRef.current);
      toastTimerRef.current = window.setTimeout(() => setToast(null), 2600);
    },
    [],
  );

  const handleBrandClick = () => {
    const now = Date.now();
    if (now - brandClicksRef.current.lastTime < 500) {
      brandClicksRef.current.count += 1;
    } else {
      brandClicksRef.current.count = 1;
    }
    brandClicksRef.current.lastTime = now;

    if (brandClicksRef.current.count >= 3) {
      launchConfetti();
      setBrandQuip('Diagnostics confetti unlocked.');
      brandClicksRef.current.count = 0;
    } else {
      const randomQuip = MAKIMA_QUIPS[Math.floor(Math.random() * MAKIMA_QUIPS.length)];
      setBrandQuip(randomQuip);
    }

    if (brandQuipTimerRef.current !== null) window.clearTimeout(brandQuipTimerRef.current);
    brandQuipTimerRef.current = window.setTimeout(() => setBrandQuip(null), 3200);
  };

  const handleSurprisePrompt = () => {
    const randomPrompt = SURPRISE_PROMPTS[Math.floor(Math.random() * SURPRISE_PROMPTS.length)];
    setDraft(randomPrompt);
    input.current?.focus();
  };

  const handleChatScroll = useCallback((e: React.UIEvent<HTMLDivElement>) => {
    const target = e.currentTarget;
    if (scrollRafRef.current !== null) return;
    scrollRafRef.current = window.requestAnimationFrame(() => {
      scrollRafRef.current = null;
      const isUp = target.scrollHeight - target.scrollTop - target.clientHeight > 180;
      setShowScrollBottom((prev) => (prev !== isUp ? isUp : prev));
    });
  }, []);

  const adjustComposerHeight = useCallback((target: HTMLTextAreaElement) => {
    window.requestAnimationFrame(() => {
      target.style.height = 'auto';
      const nextHeight = `${Math.min(Math.max(target.scrollHeight, 56), 220)}px`;
      if (target.style.height !== nextHeight) {
        target.style.height = nextHeight;
      }
    });
  }, []);

  const scrollToBottom = () => {
    chatScrollRef.current?.scrollTo({
      top: chatScrollRef.current.scrollHeight,
      behavior: 'smooth',
    });
    setShowScrollBottom(false);
  };

  const handleEvent = useCallback((event: StreamEvent) => {
    eventsBufferRef.current = [...eventsBufferRef.current.slice(-99), event];
    if (settingsOpenRef.current) {
      if (eventsFlushTimerRef.current === null) {
        eventsFlushTimerRef.current = window.setTimeout(() => {
          eventsFlushTimerRef.current = null;
          if (settingsOpenRef.current) {
            setEvents(eventsBufferRef.current);
          }
        }, 200);
      }
    }

    const taskId = String(event.task_id ?? '');
    if (typeof event.session_id === 'string' && event.session_id.trim()) {
      const incomingSessionId = event.session_id.trim();
      setCurrentSessionId((prev) => {
        if (!prev) {
          localStorage.setItem('makima.current_session', incomingSessionId);
          return incomingSessionId;
        }
        return prev;
      });
    }

    if (event.type === 'message') {
      if (chunkRafRef.current !== null) {
        window.cancelAnimationFrame(chunkRafRef.current);
        chunkRafRef.current = null;
      }
      delete chunkBufferRef.current[taskId];
      playChime();
      const content = String(event.content ?? '');
      const suggestions = Array.isArray(event.suggestions)
        ? event.suggestions.map(String).filter(Boolean)
        : [];
      const artifacts = (
        Array.isArray(event.artifacts) ? event.artifacts.map((item) => normalizeArtifact(item)) : []
      ).concat(detectArtifacts(content));
      const incomingSteps = Array.isArray(event.steps)
        ? (event.steps as ExecutionStep[])
        : undefined;

      setMessages((current) => {
        const hasAssistant = current.some(
          (item) => item.id === taskId && item.role === 'assistant',
        );
        if (hasAssistant) {
          return current.map((item) => {
            if (item.id === taskId && item.role === 'assistant') {
              return {
                ...item,
                content,
                artifacts,
                suggestions,
                pending: false,
                steps: incomingSteps || item.steps,
                currentStage: undefined,
              };
            }
            return item;
          });
        }
        return [
          ...current,
          {
            id: taskId,
            role: 'assistant',
            content,
            artifacts,
            suggestions,
            pending: false,
            steps: incomingSteps,
            createdAt: Date.now(),
          },
        ];
      });

      const currentSettings = lastSettingsRef.current;
      if (currentSettings.read_aloud && 'speechSynthesis' in window) {
        window.speechSynthesis.cancel();
        const utterance = new SpeechSynthesisUtterance(content);
        utterance.rate = currentSettings.voice_speed;
        window.speechSynthesis.speak(utterance);
      }
    } else if (event.type === 'chunk') {
      const delta = String(event.delta ?? '');
      if (delta) {
        chunkBufferRef.current[taskId] = (chunkBufferRef.current[taskId] || '') + delta;
        if (chunkRafRef.current === null) {
          chunkRafRef.current = window.requestAnimationFrame(() => {
            chunkRafRef.current = null;
            const buffered = { ...chunkBufferRef.current };
            chunkBufferRef.current = {};
            setMessages((current) => {
              let updated = false;
              const next = current.map((item) => {
                const bDelta =
                  buffered[item.id] ||
                  (item.pending && Object.keys(buffered).length === 1
                    ? Object.values(buffered)[0]
                    : '');
                if (item.role === 'assistant' && (buffered[item.id] !== undefined || (item.pending && bDelta))) {
                  updated = true;
                  return {
                    ...item,
                    content: (item.content || '') + bDelta,
                    pending: true,
                    currentStage: undefined,
                  };
                }
                return item;
              });
              if (!updated) {
                for (const [tid, d] of Object.entries(buffered)) {
                  if (!next.some((m) => m.id === tid && m.role === 'assistant')) {
                    next.push({
                      id: tid || `task_${Date.now()}`,
                      role: 'assistant',
                      content: d,
                      pending: true,
                      createdAt: Date.now(),
                    });
                  }
                }
              }
              return next;
            });
          });
        }
      }
    } else if (event.type === 'permission_request') {
      const permissionId = String(event.permission_id || event.id || '');
      const callId = String(event.call_id || '');
      const toolName = String(event.tool || event.name || '');
      const args = (event.arguments as Record<string, unknown>) || {};
      setMessages((current) => {
        const nextStep: ExecutionStep = {
          id: callId || permissionId,
          name: toolName,
          type: 'tool',
          arguments: args,
          status: 'awaiting_approval',
          permission_id: permissionId,
          stage: 'Waiting for permission...',
          timestamp: Date.now(),
        };
        const hasAssistant = current.some(
          (item) => item.role === 'assistant' && (taskId ? item.id === taskId : item.pending),
        );
        if (hasAssistant) {
          return current.map((item) => {
            if (item.role === 'assistant' && (taskId ? item.id === taskId : item.pending)) {
              const prevSteps = item.steps || [];
              let updatedExisting = false;
              const updatedSteps = prevSteps.map((step) => {
                if (
                  !updatedExisting &&
                  ((callId && step.id === callId) ||
                    (step.type === 'tool' && step.name === toolName && step.status === 'running'))
                ) {
                  updatedExisting = true;
                  return {
                    ...step,
                    status: 'awaiting_approval' as const,
                    permission_id: permissionId,
                    stage: 'Waiting for permission...',
                  };
                }
                return step;
              });
              return {
                ...item,
                steps: updatedExisting ? updatedSteps : [...prevSteps, nextStep],
                currentStage: `Waiting for permission: ${toolName}...`,
              };
            }
            return item;
          });
        }
        return [
          ...current,
          {
            id: taskId || `task_${Date.now()}`,
            role: 'assistant',
            content: '',
            pending: true,
            steps: [nextStep],
            currentStage: `Waiting for permission: ${toolName}...`,
            createdAt: Date.now(),
          },
        ];
      });
    } else if (event.type === 'tool_call') {
      const callId = String(event.id || `tool_${Date.now()}`);
      const toolName = String(event.name || '');
      const args = (event.arguments as Record<string, unknown>) || {};
      setMessages((current) =>
        current.map((item) => {
          if (item.id === taskId && item.role === 'assistant') {
            const prevSteps = item.steps || [];
            const nextStep: ExecutionStep = {
              id: callId,
              type: 'tool',
              name: toolName,
              arguments: args,
              status: 'running',
              timestamp: Date.now(),
            };
            return {
              ...item,
              steps: [...prevSteps, nextStep],
              currentStage: `Executing ${toolName}...`,
            };
          }
          return item;
        }),
      );
    } else if (event.type === 'tool_result') {
      const callId = String(event.id || '');
      const toolName = String(event.name || '');
      const result = event.result;
      const isFailed =
        (typeof result === 'string' &&
          (result.startsWith('[TOOL_FAILED') ||
            result.startsWith('[TOOL_DISABLED') ||
            result.startsWith('[TOOL_PERMISSION_DENIED'))) ||
        (typeof result === 'object' &&
          result !== null &&
          (Boolean((result as Record<string, unknown>).success === false) ||
            Boolean((result as Record<string, unknown>).error)));
      const errText = isFailed
        ? typeof result === 'string'
          ? result
          : String((result as Record<string, unknown>).error || 'Tool execution failed')
        : undefined;
      const durationMs = typeof event.duration_ms === 'number' ? event.duration_ms : undefined;

      setMessages((current) =>
        current.map((item) => {
          if (item.id === taskId && item.role === 'assistant') {
            const prevSteps = item.steps || [];
            const updatedSteps: ExecutionStep[] = prevSteps.map((step: ExecutionStep) => {
              if (
                step.id === callId ||
                (step.type === 'tool' &&
                  step.name === toolName &&
                  (step.status === 'running' || step.status === 'awaiting_approval'))
              ) {
                const stepStatus: 'failed' | 'completed' = isFailed ? 'failed' : 'completed';
                return {
                  ...step,
                  status: stepStatus,
                  result,
                  error: errText,
                  durationMs:
                    durationMs || (step.timestamp ? Date.now() - step.timestamp : undefined),
                };
              }
              return step;
            });
            return { ...item, steps: updatedSteps };
          }
          return item;
        }),
      );
    } else if (event.type === 'thought') {
      const thoughtContent = String(event.content || '').trim();
      if (thoughtContent) {
        setMessages((current) =>
          current.map((item) => {
            if (item.id === taskId && item.role === 'assistant') {
              const prevSteps = item.steps || [];
              const thoughtStep: ExecutionStep = {
                id: `thought_${event.turn || Date.now()}`,
                type: 'thought',
                stage: thoughtContent,
                status: 'completed',
                timestamp: Date.now(),
              };
              return { ...item, steps: [...prevSteps, thoughtStep] };
            }
            return item;
          }),
        );
      }
    } else if (event.type === 'status') {
      const stage = String(event.stage || '').trim();
      if (stage && stage !== 'completed') {
        setMessages((current) =>
          current.map((item) => {
            if (item.id === taskId && item.role === 'assistant') {
              return { ...item, currentStage: stage };
            }
            return item;
          }),
        );
      }
    } else if (event.type === 'artifact_ready' && event.artifact) {
      const artifact = normalizeArtifact(event.artifact);
      setMessages((current) =>
        current.map((item) =>
          item.id === taskId && item.role === 'assistant'
            ? { ...item, artifacts: [...(item.artifacts ?? []), artifact] }
            : item,
        ),
      );
    } else if (event.type === 'artifact_error' || event.type === 'error') {
      const errorMsg = String(event.message ?? 'Makima could not complete this task.');
      setMessages((current) =>
        current.map((item) => {
          if (item.id === taskId && item.role === 'assistant') {
            const updatedSteps: ExecutionStep[] = (item.steps || []).map((step: ExecutionStep) =>
              step.status === 'running' || step.status === 'awaiting_approval'
                ? { ...step, status: 'failed', error: errorMsg }
                : step,
            );
            const incomingSteps = Array.isArray(event.steps)
              ? (event.steps as ExecutionStep[])
              : updatedSteps;
            return {
              ...item,
              pending: false,
              error: errorMsg,
              steps: incomingSteps,
              currentStage: undefined,
            };
          }
          return item;
        }),
      );
    } else if (event.type === 'task_cancelled') {
      const cancelMsg = 'Task cancelled.';
      setMessages((current) =>
        current.map((item) => {
          if (item.id === taskId && item.role === 'assistant') {
            const updatedSteps: ExecutionStep[] = (item.steps || []).map((step: ExecutionStep) =>
              step.status === 'running' || step.status === 'awaiting_approval'
                ? { ...step, status: 'failed', error: cancelMsg }
                : step,
            );
            const incomingSteps = Array.isArray(event.steps)
              ? (event.steps as ExecutionStep[])
              : updatedSteps;
            return {
              ...item,
              pending: false,
              error: cancelMsg,
              steps: incomingSteps,
              currentStage: undefined,
            };
          }
          return item;
        }),
      );
    }
  }, []);

  const onSocketNotice = useCallback((message: string) => notify(message, 'error'), [notify]);
  const socket = useMakimaSocket({
    configuredUrl: settings.ws_url?.trim() || DEFAULT_SETTINGS.ws_url,
    onEvent: handleEvent,
    onNotice: onSocketNotice,
  });
  const connection = socket.connectionState;

  const handleStop = useCallback(
    (targetTaskId?: string) => {
      socket.stop();
      setMessages((current) =>
        current.map((item) => {
          if (item.role === 'assistant' && item.pending && (!targetTaskId || item.id === targetTaskId)) {
            const updatedSteps: ExecutionStep[] = (item.steps || []).map((step: ExecutionStep) =>
              step.status === 'running' || step.status === 'awaiting_approval'
                ? { ...step, status: 'failed', error: 'Stopped by user' }
                : step,
            );
            return {
              ...item,
              pending: false,
              error: 'Task cancelled.',
              steps: updatedSteps,
              currentStage: undefined,
            };
          }
          return item;
        }),
      );
      notify('Response generation stopped', 'info');
    },
    [notify, socket],
  );

  const handlePermissionResponse = useCallback(
    (permissionId: string, allowed: boolean) => {
      const sent = socket.send(
        JSON.stringify({ type: 'permission_response', permission_id: permissionId, allowed }),
      );
      if (!sent) {
        notify('Unable to send permission decision: WebSocket is disconnected.', 'error');
        return;
      }
      setMessages((current) =>
        current.map((item) => {
          if (!item.steps) return item;
          const updatedSteps: ExecutionStep[] = item.steps.map((step) => {
            if (step.permission_id === permissionId || step.id === permissionId) {
              return {
                ...step,
                status: allowed ? 'running' : 'failed',
                stage: allowed ? 'Permission granted. Executing...' : 'Permission denied by user.',
                error: allowed ? undefined : 'Execution denied by user',
              };
            }
            return step;
          });
          return { ...item, steps: updatedSteps };
        }),
      );
    },
    [notify, socket],
  );

  const refresh = useCallback(async () => {
    const results = await Promise.allSettled([
      api.status(),
      api.connectors(),
      api.tools(),
      api.telemetry(),
    ]);
    const [statusResult, connectorResult, toolsResult, telemetryResult] = results;
    if (statusResult.status === 'fulfilled') {
      setStatus(statusResult.value);
      setBackends(Object.values(statusResult.value.providers.backends));
    }
    if (connectorResult.status === 'fulfilled') setConnectors(connectorResult.value.connectors);
    if (toolsResult.status === 'fulfilled') setTools(toolsResult.value.tools);
    if (telemetryResult.status === 'fulfilled') {
      setTelemetry(telemetryResult.value.events.slice(-100));
    }
    const rejected = results.find((result) => result.status === 'rejected');
    if (rejected?.status === 'rejected') {
      const message = userFacingError(rejected.reason);
      setApiError(message);
      throw rejected.reason;
    }
    setApiError('');
  }, []);

  useEffect(() => {
    lastSettingsRef.current = settings;
    document.documentElement.setAttribute('data-theme', settings.theme);
    document.documentElement.dataset.theme = settings.theme;
    try {
      localStorage.setItem('makima.theme', settings.theme);
    } catch {}
    const metaTheme = document.querySelector('meta[name="theme-color"]');
    if (metaTheme) {
      metaTheme.setAttribute('content', settings.theme === 'light' ? '#F4F4F5' : '#09090B');
    }
  }, [settings]);

  useEffect(() => {
    if (!settings.local_session_persistence) return;
    try {
      saveSession(settings, messages);
    } catch {
      notify('Session storage is full; older messages were not saved.', 'error');
    }
  }, [messages, notify, settings]);

  useEffect(() => {
    refresh().catch((error) => notify(userFacingError(error), 'error'));
  }, [notify, refresh]);

  const syncSessionMessages = useCallback(async (activeId: string) => {
    if (!activeId) return;
    try {
      const detail = await api.getSession(activeId);
      if (detail.session?.messages?.length) {
        setSessionName(detail.session.title);
        setMessages(
          detail.session.messages
            .filter((m) => m.role !== 'system')
            .map((message) => {
              const metadataArtifacts = Array.isArray(message.metadata?.artifacts)
                ? (message.metadata.artifacts as unknown[]).map((item) => normalizeArtifact(item))
                : [];
              const detected =
                message.role === 'assistant' ? detectArtifacts(message.content) : [];
              const combinedArtifacts = metadataArtifacts.concat(detected);
              return {
                id: message.id,
                role: message.role === 'assistant' ? 'assistant' : 'user',
                content: message.content,
                artifacts: combinedArtifacts.length ? combinedArtifacts : undefined,
                suggestions: Array.isArray(message.metadata?.suggestions)
                  ? (message.metadata.suggestions as string[])
                  : undefined,
                steps: Array.isArray(message.metadata?.steps)
                  ? (message.metadata.steps as ExecutionStep[])
                  : undefined,
                createdAt: message.created_at,
              };
            }),
        );
      }
    } catch {
      /* keep local cache */
    }
  }, []);

  useEffect(() => {
    if (connection === 'connected' && currentSessionId) {
      const hasPending = messagesRef.current.some((m) => m.role === 'assistant' && m.pending);
      if (hasPending) {
        void syncSessionMessages(currentSessionId);
      }
    }
  }, [connection, currentSessionId, syncSessionMessages]);

  const refreshSessions = useCallback(
    async (query = sessionSearch) => {
      try {
        const response = await api.sessions(query, true);
        setSessions(response.sessions);
        const persistedSessionId =
          currentSessionId || localStorage.getItem('makima.current_session') || '';
        if (persistedSessionId && !messagesRef.current.length) {
          await syncSessionMessages(persistedSessionId);
        }
      } catch {
        // Local cache remains usable when API is offline.
      }
    },
    [currentSessionId, sessionSearch, syncSessionMessages],
  );

  useEffect(() => {
    void refreshSessions('');
  }, [refreshSessions]);

  useEffect(() => {
    if (view !== 'telemetry') return undefined;
    const timer = window.setInterval(() => {
      refresh().catch(() => undefined);
    }, 5000);
    return () => window.clearInterval(timer);
  }, [refresh, view]);

  useEffect(() => {
    if (socket.taskState !== 'interrupted' && connection !== 'offline') return;
    setMessages((current) =>
      current.map((item) =>
        item.role === 'assistant' && item.pending
          ? {
              ...item,
              pending: false,
              error:
                'Connection interrupted (server stopped or disconnected). Review the prompt and retry explicitly.',
            }
          : item,
      ),
    );
  }, [connection, socket.taskState]);

  useEffect(() => {
    if (socket.taskState !== 'running') return undefined;
    const handleBeforeUnload = (event: BeforeUnloadEvent) => {
      event.preventDefault();
      event.returnValue =
        'A task is currently running in Makima. Leaving or going back will interrupt the task.';
      return event.returnValue;
    };
    window.addEventListener('beforeunload', handleBeforeUnload);
    return () => window.removeEventListener('beforeunload', handleBeforeUnload);
  }, [socket.taskState]);

  useEffect(() => {
    try {
      window.history.pushState({ makimaApp: true }, '', window.location.href);
    } catch {
      /* ignore */
    }
    const handlePopState = () => {
      try {
        window.history.pushState({ makimaApp: true }, '', window.location.href);
      } catch {
        /* ignore */
      }
      if (socket.taskState === 'running') {
        notify('Accidental navigation prevented while Makima task is active.', 'info');
      }
    };
    window.addEventListener('popstate', handlePopState);
    return () => window.removeEventListener('popstate', handlePopState);
  }, [notify, socket.taskState]);

  const clearChat = useCallback(async () => {
    setMessages([]);
    setAttachments([]);
    setDraft('');
    setView('chat');
    setSessionName('New session');
    setMobileMenuOpen(false);
    if (input.current) input.current.style.height = 'auto';
    try {
      const created = await api.createSession('New session', settings.active_backend);
      setCurrentSessionId(created.session.id);
      localStorage.setItem('makima.current_session', created.session.id);
      await refreshSessions('');
    } catch {
      localStorage.removeItem('makima.current_session');
      setCurrentSessionId('');
    }
    notify('New blank session ready', 'info');
  }, [notify, refreshSessions, settings.active_backend]);

  const clearChatRef = useRef(clearChat);
  useEffect(() => {
    clearChatRef.current = clearChat;
  }, [clearChat]);

  const handleStopRef = useRef(handleStop);
  useEffect(() => {
    handleStopRef.current = handleStop;
  }, [handleStop]);

  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      const modifier = event.ctrlKey || event.metaKey;
      if (event.key === 'Escape') {
        if (sessionDrawerOpenRef.current) {
          event.preventDefault();
          setSessionDrawerOpen(false);
          return;
        }
        if (
          settingsOpenRef.current ||
          pluginsOpenRef.current ||
          fullscreenRef.current !== null
        ) {
          return;
        }
        if (messagesRef.current.some((m) => m.role === 'assistant' && m.pending)) {
          handleStopRef.current();
        }
      }
      if (modifier && event.shiftKey && event.key.toLowerCase() === 'n') {
        event.preventDefault();
        void clearChatRef.current();
      }
      if (modifier && event.shiftKey && event.key.toLowerCase() === 'o') {
        event.preventDefault();
        input.current?.focus();
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, []);


  useEffect(() => {
    if (!sessionDrawerOpen) return undefined;
    const prevFocus = document.activeElement as HTMLElement | null;
    const focusTimer = window.setTimeout(() => sessionSearchInputRef.current?.focus(), 10);
    return () => {
      window.clearTimeout(focusTimer);
      prevFocus?.focus?.();
    };
  }, [sessionDrawerOpen]);

  useEffect(() => {
    if (!settingsOpen) return;
    refresh().catch((error) => notify(userFacingError(error), 'error'));
  }, [notify, refresh, settingsOpen]);

  const updateSettings = async (patch: Partial<UiSettings>) => {
    const previous = settings;
    const next = { ...settings, ...patch };
    setSettings(next);

    // Immediately persist visual theme locally so it never fails even if backend is offline
    if (patch.theme) {
      try {
        localStorage.setItem('makima.theme', patch.theme);
        document.documentElement.setAttribute('data-theme', patch.theme);
        document.documentElement.dataset.theme = patch.theme;
      } catch {
        // ignore
      }
    }

    try {
      const response = await api.saveSettings(patch);
      setSettings((current) => ({ ...current, ...response.settings }));
      notify('Settings saved', 'success');
    } catch (error) {
      // If only theme was being toggled and backend is offline, preserve the user's local choice!
      if (patch.theme && Object.keys(patch).length === 1) {
        console.warn('Backend offline, theme saved locally:', error);
        notify(`Theme set to ${patch.theme} (saved locally)`, 'info');
        return;
      }
      setSettings(previous);
      notify(`Settings rolled back — ${userFacingError(error, 'backend save failed')}`, 'error');
      throw error;
    }
  };

  const updateConnector = async (id: string, enabled: boolean) => {
    const previous = connectors;
    setConnectors(
      previous.map((connector) =>
        connector.id === id
          ? { ...connector, enabled, health: enabled ? 'checking' : 'disabled' }
          : connector,
      ),
    );
    try {
      const response = await api.saveConnector(id, enabled);
      setConnectors((current) =>
        current.map((connector) => (connector.id === id ? response.connector : connector)),
      );
      notify(`${id} ${enabled ? 'enabled' : 'disabled'}`, 'success');
    } catch (error) {
      setConnectors(previous);
      notify(`Connector change rolled back — ${userFacingError(error)}`, 'error');
      throw error;
    }
  };

  const checkConnector = async (id: string) => {
    try {
      const response = await api.checkConnector(id);
      setConnectors((current) =>
        current.map((connector) => (connector.id === id ? response.connector : connector)),
      );
      notify(`${id} health checked`, 'success');
    } catch (error) {
      notify(userFacingError(error, 'Connector health check failed.'), 'error');
      throw error;
    }
  };

  const configureConnector = async (id: string, credential: string, bridgeUrl?: string) => {
    try {
      const response = await api.configureConnector(id, credential, bridgeUrl);
      setConnectors((current) => current.map((c) => (c.id === id ? response.connector : c)));
      notify(response.message || `Authorized ${id}`, 'success');
      return response;
    } catch (error) {
      notify(userFacingError(error, `Failed to authorize ${id}`), 'error');
      throw error;
    }
  };

  const disconnectConnector = async (id: string) => {
    try {
      const response = await api.disconnectConnector(id);
      setConnectors((current) => current.map((c) => (c.id === id ? response.connector : c)));
      notify(response.message || `Disconnected ${id}`, 'info');
      return response;
    } catch (error) {
      notify(userFacingError(error, `Failed to disconnect ${id}`), 'error');
      throw error;
    }
  };

  const updateTool = async (name: string, enabled: boolean) => {
    const previous = tools;
    setTools(
      previous.map((tool) =>
        tool.function?.name === name
          ? { ...tool, enabled, status: enabled ? 'checking' : 'disabled' }
          : tool,
      ),
    );
    try {
      await api.saveTool(name, enabled);
      notify(`${name} ${enabled ? 'enabled' : 'disabled'}`, 'success');
    } catch (error) {
      setTools(previous);
      notify(`Tool change rolled back — ${userFacingError(error)}`, 'error');
      throw error;
    }
  };

  const checkTool = async (name: string) => {
    try {
      const response = await api.checkTool(name);
      setTools((current) =>
        current.map((tool) =>
          tool.function?.name === name
            ? { ...tool, status: response.status, enabled: response.enabled }
            : tool,
        ),
      );
      notify(`${name} health checked`, 'success');
    } catch (error) {
      notify(userFacingError(error, 'Tool health check failed.'), 'error');
      throw error;
    }
  };

  const reset = async () => {
    setSettings(DEFAULT_SETTINGS);
    setMessages([]);
    clearSession();
    localStorage.removeItem('makima.current_session');
    setCurrentSessionId('');
    try {
      await api.saveSettings(DEFAULT_SETTINGS);
      notify('Defaults restored', 'success');
    } catch (error) {
      notify(`Defaults applied locally — ${userFacingError(error)}`, 'error');
    }
  };

  const addFiles = async (files: FileList | File[]) => {
    const selected = Array.from(files);
    if (!selected.length) return;
    if (attachments.length + selected.length > MAX_ATTACHMENTS) {
      notify(`Attach up to ${MAX_ATTACHMENTS} files per message.`, 'error');
      return;
    }
    const next: ChatAttachment[] = [];
    for (const file of selected) {
      if (file.size > MAX_FILE_BYTES) {
        notify(`${file.name} is larger than 8 MB and was skipped.`, 'error');
        continue;
      }
      const attachment: ChatAttachment = {
        id: uid(),
        name: file.name.slice(0, 180),
        mimeType: file.type || 'application/octet-stream',
        size: file.size,
      };
      if (isTextAttachment(file)) {
        try {
          attachment.textPreview = (await file.text()).slice(0, MAX_TEXT_PREVIEW);
          if (file.size > MAX_TEXT_PREVIEW) {
            attachment.textPreview += '\n[...preview truncated for safety...]';
          }
        } catch {
          notify(`Could not read ${file.name}.`, 'error');
          continue;
        }
      }
      next.push(attachment);
    }
    if (next.length) {
      setAttachments((current) => [...current, ...next]);
      notify(`${next.length} file${next.length === 1 ? '' : 's'} attached`, 'success');
    }
    if (fileInput.current) fileInput.current.value = '';
  };

  const handleOpenAttachment = useCallback(
    (att: { id: string; name: string; size: number; mimeType?: string; textPreview?: string }) => {
      const ext = att.name.split('.').pop()?.toLowerCase() || 'txt';
      const lang =
        ext === 'py'
          ? 'python'
          : ext === 'ts' || ext === 'tsx'
            ? 'typescript'
            : ext === 'js' || ext === 'jsx'
              ? 'javascript'
              : ext === 'json'
                ? 'json'
                : ext === 'md'
                  ? 'markdown'
                  : ext === 'html'
                    ? 'html'
                    : ext === 'css'
                      ? 'css'
                      : ext === 'yaml' || ext === 'yml'
                        ? 'yaml'
                        : ext === 'sh' || ext === 'bash' || ext === 'ps1'
                          ? 'bash'
                          : 'text';

      const content =
        att.textPreview ||
        `// Attachment: ${att.name}\n// File size: ${formatBytes(att.size)}\n// MIME type: ${att.mimeType || 'unknown'}\n// Binary or non-text preview not available in plain text.`;

      setCanvas({
        id: `attachment_${att.id}`,
        kind: 'code',
        title: att.name,
        content,
        language: lang,
      });
      notify(`Opened ${att.name} in Canvas`, 'info');
    },
    [notify],
  );

  const send = useCallback(
    async (customPrompt?: string) => {
      const isCustom = typeof customPrompt === 'string';
      const content = isCustom ? customPrompt.trim() : draft.trim();
      const activeAttachments = isCustom ? [] : attachments;
      if (!content && !activeAttachments.length) {
        return;
      }
      if (socket.activeTaskId) {
        notify('A task is currently running. Stop or wait for it to complete.', 'info');
        return;
      }
      if (connection !== 'connected') {
        notify(
          'Makima backend runtime is offline. Run "python -m makima" in your terminal to start the server.',
          'error',
        );
        return;
      }

      let sessionId = currentSessionId;
      const isDefaultTitle =
        sessionName === 'New session' ||
        sessionName === 'Untitled' ||
        !sessionName.trim() ||
        messages.length === 0;

      const autoTitle = content ? generateChatTitle(content) : 'New session';
      const effectiveTitle = isDefaultTitle && content ? autoTitle : sessionName;

      if (!sessionId) {
        try {
          const created = await api.createSession(effectiveTitle, settings.active_backend);
          sessionId = created.session.id;
          setCurrentSessionId(sessionId);
          setSessionName(effectiveTitle);
          localStorage.setItem('makima.current_session', sessionId);
          void refreshSessions('');
        } catch {
          /* WebSocket remains usable without persistence */
        }
      } else if (isDefaultTitle && content) {
        setSessionName(effectiveTitle);
        api
          .updateSession(sessionId, { title: effectiveTitle })
          .then(() => refreshSessions(''))
          .catch(() => {});
      }

      const taskId = uid();
      const requestContent =
        content || 'Please inspect the attached file(s) and summarize anything important.';
      const thinkingMode = settings.thinking_mode || 'off';
      const payload = JSON.stringify({
        type: 'user_message',
        task_id: taskId,
        message_id: `message_${taskId}`,
        session_id: sessionId || undefined,
        content: requestContent,
        attachments: activeAttachments.map(({ id, name, mimeType, size, textPreview }) => ({
          id,
          name,
          mime_type: mimeType,
          size,
          text_preview: textPreview,
        })),
        task: thinkingMode === 'on' ? 'deep_reasoning' : 'fast_chat',
        thinking_mode: thinkingMode,
        max_turns: settings.max_turns,
        temperature: settings.temperature,
        system_prompt: settings.system_prompt || undefined,
        backend: settings.active_backend || undefined,
      });

      const createdAt = Date.now();
      playWhoosh();
      setMessages((current) => [
        ...current.map((item) => (item.pending ? { ...item, pending: false } : item)),
        {
          id: taskId,
          role: 'user',
          content: content || 'Please inspect the attached file(s).',
          attachments: activeAttachments,
          createdAt,
        },
        { id: taskId, role: 'assistant', content: '', pending: true, createdAt },
      ]);
      if (!isCustom) {
        setDraft('');
        setAttachments([]);
        if (input.current) input.current.style.height = 'auto';
      }
      setView('chat');
      if (!socket.send(payload, taskId)) {
        notify('Makima is reconnecting. Send again when the connection is live.', 'info');
      }
      void refreshSessions('');
    },
    [
      attachments,
      connection,
      currentSessionId,
      draft,
      notify,
      refreshSessions,
      sessionName,
      settings.active_backend,
      settings.max_turns,
      settings.system_prompt,
      settings.temperature,
      settings.thinking_mode,
      socket,
    ],
  );

  const sendRef = useRef(send);
  useEffect(() => {
    sendRef.current = send;
  }, [send]);

  const copyMessage = useCallback(
    async (id: string, content: string) => {
      if (!content) return;
      try {
        await navigator.clipboard.writeText(content);
        setCopiedMessage(id);
        if (copyTimerRef.current !== null) window.clearTimeout(copyTimerRef.current);
        copyTimerRef.current = window.setTimeout(
          () => setCopiedMessage((current) => (current === id ? null : current)),
          1500,
        );
        notify('Message copied', 'success');
      } catch {
        notify('Clipboard access was not available.', 'error');
      }
    },
    [notify],
  );

  const handleCopy = useCallback(
    (content: string, id?: string) => {
      if (id) void copyMessage(id, content);
    },
    [copyMessage],
  );

  const loadSession = async (summary: SessionSummary) => {
    try {
      const response = await api.getSession(summary.id);
      setCurrentSessionId(summary.id);
      localStorage.setItem('makima.current_session', summary.id);
      setSessionName(response.session.title);
      setMessages(
        response.session.messages
          .filter((message) => message.role !== 'system')
          .map((message) => {
            const metadataArtifacts = Array.isArray(message.metadata?.artifacts)
              ? (message.metadata.artifacts as unknown[]).map((item) => normalizeArtifact(item))
              : [];
            const detected = message.role === 'assistant' ? detectArtifacts(message.content) : [];
            const combined = metadataArtifacts.concat(detected);
            return {
              id: message.id,
              role: message.role === 'assistant' ? 'assistant' : 'user',
              content: message.content,
              artifacts: combined.length ? combined : undefined,
              suggestions: Array.isArray(message.metadata?.suggestions)
                ? (message.metadata.suggestions as string[])
                : undefined,
              steps: Array.isArray(message.metadata?.steps)
                ? (message.metadata.steps as ExecutionStep[])
                : undefined,
              createdAt: message.created_at,
            };
          }),
      );
      setView('chat');
      setSessionDrawerOpen(false);
      setMobileMenuOpen(false);
    } catch {
      notify('Could not open that session.', 'error');
    }
  };

  const updateSession = async (
    id: string,
    patch: Partial<Pick<SessionSummary, 'title' | 'pinned' | 'archived'>>,
  ) => {
    try {
      await api.updateSession(id, patch);
      await refreshSessions(sessionSearch);
    } catch (error) {
      notify(userFacingError(error), 'error');
    }
  };

  const deleteSession = async (id: string, e?: React.MouseEvent) => {
    if (e) e.stopPropagation();
    try {
      await api.deleteSession(id);
      notify('Session deleted', 'info');
      if (id === currentSessionId) {
        await clearChat();
      } else {
        await refreshSessions(sessionSearch);
      }
    } catch (error) {
      notify(userFacingError(error, 'Could not delete session'), 'error');
    }
  };

  const exportCurrentSession = async () => {
    if (!currentSessionId) return;
    try {
      const payload = await api.exportSession(currentSessionId);
      const blob = new Blob([JSON.stringify(payload, null, 2)], { type: 'application/json' });
      const url = URL.createObjectURL(blob);
      const anchor = document.createElement('a');
      anchor.href = url;
      anchor.download = `${sessionName.replace(/[^a-z0-9-_]+/gi, '-').toLowerCase() || 'makima-session'}.json`;
      anchor.click();
      URL.revokeObjectURL(url);
      notify('Session exported', 'success');
    } catch (error) {
      notify(userFacingError(error), 'error');
    }
  };

  const handleRetry = useCallback((message: ChatMessageData) => {
    const original = messagesRef.current.find(
      (item) => item.id === message.id && item.role === 'user',
    );
    setDraft(original?.content ?? message.content);
    setAttachments(
      original?.attachments ??
        message.attachments?.map((attachment) => ({
          ...attachment,
          mimeType: 'application/octet-stream',
        })) ??
        [],
    );
    input.current?.focus();
    setView('chat');
  }, []);

  const handleSelectSuggestion = useCallback((suggestion: string) => {
    void sendRef.current(suggestion);
  }, []);

  const artifacts = useMemo(() => messages.flatMap((message) => message.artifacts ?? []), [messages]);

  const handleUpdateArtifact = useCallback(
    (updated: Artifact) => {
      setCanvas(updated);
      setMessages((current) =>
        current.map((message) => {
          if (!message.artifacts?.some((item) => item.id === updated.id)) return message;
          return {
            ...message,
            artifacts: message.artifacts.map((item) => (item.id === updated.id ? updated : item)),
          };
        }),
      );
      notify(`Saved "${updated.title || updated.kind}" to workspace`, 'success');
    },
    [notify],
  );

  const handleAskMakimaInCanvas = useCallback(
    (instruction: string, currentContent: string, artifact: Artifact) => {
      const language = artifact.language || artifact.kind;
      const prompt = `[CANVAS COLLABORATIVE EDIT]
Artifact: ${artifact.title || artifact.kind} (${language})
Instruction: ${instruction}

Current Canvas Content:
\`\`\`${artifact.language || ''}
${currentContent}
\`\`\`

Please apply the requested changes, explain what was modified, and provide the updated version in an artifact/code block.`;
      void send(prompt);
      notify('Instruction sent to Makima. Watch chat for updates.', 'info');
    },
    [notify, send],
  );

  const activeBackendObj = useMemo(
    () => backends.find((b) => b.id === settings.active_backend),
    [backends, settings.active_backend],
  );
  const activeBackendLabel = activeBackendObj
    ? activeBackendObj.model || activeBackendObj.id
    : 'Auto cascade';

  const isGenerating = Boolean(
    socket.activeTaskId || messages.some((m) => m.role === 'assistant' && m.pending),
  );
  const canSend =
    !isGenerating && Boolean(draft.trim() || attachments.length);
  const pageTitle =
    view === 'chat' ? sessionName : view === 'artifacts' ? 'Artifacts Studio' : 'System Telemetry';

  const filteredSessions = useMemo(
    () => sessions.filter((s) => !sessionFilterPinned || s.pinned),
    [sessions, sessionFilterPinned],
  );


  return (
    <div
      className={`mk-app ${isOverlay ? 'is-overlay' : ''}`}
      onDragOver={(e) => {
        e.preventDefault();
        setDropActive(true);
      }}
      onDragLeave={(e) => {
        if (!e.currentTarget.contains(e.relatedTarget as Node)) {
          setDropActive(false);
        }
      }}
      onDrop={(e) => {
        e.preventDefault();
        setDropActive(false);
        if (e.dataTransfer.files.length) {
          void addFiles(e.dataTransfer.files);
        }
      }}
    >
      {/* ─── 1. Left Command Rail / Sidebar ─── */}
      {!isOverlay && (
        <aside
          className={`mk-rail ${sidebarCollapsed ? 'is-collapsed' : ''} ${mobileMenuOpen ? 'is-mobile-open' : ''}`}
          aria-label="Navigation and session rail"
        >
          {sidebarCollapsed ? (
            <div className="mk-rail-slim">
              <div className="mk-rail-slim-top">
                <button
                  type="button"
                  className="mk-slim-icon-btn"
                  onClick={() => setSidebarCollapsed(false)}
                  title="Expand sidebar"
                  aria-label="Expand sidebar"
                >
                  <PanelLeftOpen size={16} aria-hidden="true" />
                </button>
                <button
                  type="button"
                  className="mk-slim-icon-btn mk-slim-new-btn"
                  onClick={() => void clearChat()}
                  title="New session"
                  aria-label="New session"
                >
                  <Plus size={16} aria-hidden="true" />
                </button>
                <nav role="tablist" aria-label="Main Views Slim" className="flex flex-col gap-2">
                  <button
                    type="button"
                    role="tab"
                    aria-selected={view === 'chat'}
                    className={`mk-slim-icon-btn ${view === 'chat' ? 'is-active' : ''}`}
                    onClick={() => setView('chat')}
                    title="Dialogue"
                    aria-label="Dialogue"
                  >
                    <MessageSquare size={16} aria-hidden="true" />
                  </button>
                  <button
                    type="button"
                    role="tab"
                    aria-selected={view === 'artifacts'}
                    className={`mk-slim-icon-btn ${view === 'artifacts' ? 'is-active' : ''}`}
                    onClick={() => setView('artifacts')}
                    title="Artifacts"
                    aria-label="Artifacts"
                  >
                    <Layers size={16} aria-hidden="true" />
                  </button>
                  <button
                    type="button"
                    role="tab"
                    aria-selected={view === 'telemetry'}
                    className={`mk-slim-icon-btn ${view === 'telemetry' ? 'is-active' : ''}`}
                    onClick={() => setView('telemetry')}
                    title="Telemetry"
                    aria-label="Telemetry"
                  >
                    <Activity size={16} aria-hidden="true" />
                  </button>
                </nav>
              </div>
              <div className="mk-rail-slim-bottom">
                <button
                  type="button"
                  className="mk-slim-icon-btn"
                  onClick={handleBrandClick}
                  title="Makima status"
                  aria-label="Makima status"
                >
                  <MakimaMark />
                </button>
                <button
                  type="button"
                  className="mk-slim-icon-btn"
                  onClick={() => setSettingsOpen(true)}
                  title="Settings"
                  aria-label="Settings"
                >
                  <Settings size={16} aria-hidden="true" />
                </button>
              </div>
            </div>
          ) : (
            <div className="mk-sidebar-expanded">
              <div className="mk-sidebar-top">
                <div className="mk-sidebar-brand-row">
                  <button
                    type="button"
                    className="mk-brand-btn"
                    onClick={handleBrandClick}
                    title="Makima v2.0 • Click for system status"
                  >
                    <span className="mk-brand-mark">
                      <MakimaMark />
                    </span>
                    <span className="mk-brand-wordmark">Makima</span>
                  </button>
                  <button
                    type="button"
                    className="mk-sidebar-collapse-btn"
                    onClick={() => setSidebarCollapsed(true)}
                    title="Collapse sidebar"
                    aria-label="Collapse sidebar"
                  >
                    <PanelLeft size={15} />
                  </button>
                </div>

                <button
                  type="button"
                  className="mk-sidebar-new-btn"
                  onClick={() => void clearChat()}
                  title="Create new session (Ctrl+Shift+N)"
                >
                  <div className="mk-sidebar-new-btn-left">
                    <Plus size={15} aria-hidden="true" />
                    <span>New session</span>
                  </div>
                  <kbd className="mk-kbd-badge">Ctrl+Shift+N</kbd>
                </button>

                <div className="mk-sidebar-search">
                  <Search size={13} className="mk-muted-icon" aria-hidden="true" />
                  <input
                    value={sessionSearch}
                    onChange={(e) => {
                      setSessionSearch(e.target.value);
                      void refreshSessions(e.target.value);
                    }}
                    placeholder="Search sessions..."
                    aria-label="Search sessions"
                  />
                  {sessionSearch && (
                    <button
                      type="button"
                      className="mk-icon-clear"
                      onClick={() => {
                        setSessionSearch('');
                        void refreshSessions('');
                      }}
                      aria-label="Clear search"
                    >
                      <X size={12} />
                    </button>
                  )}
                </div>

                <nav className="mk-sidebar-nav" role="tablist" aria-label="Main Views">
                  <button
                    type="button"
                    role="tab"
                    aria-selected={view === 'chat'}
                    className={`mk-nav-item ${view === 'chat' ? 'is-active' : ''}`}
                    onClick={() => setView('chat')}
                    title="Dialogue Stage"
                  >
                    <MessageSquare size={15} aria-hidden="true" />
                    <span>Dialogue</span>
                  </button>
                  <button
                    type="button"
                    role="tab"
                    aria-selected={view === 'artifacts'}
                    className={`mk-nav-item ${view === 'artifacts' ? 'is-active' : ''}`}
                    onClick={() => setView('artifacts')}
                    title="Artifacts Studio"
                  >
                    <Layers size={15} aria-hidden="true" />
                    <span>Artifacts</span>
                    {artifacts.length > 0 && (
                      <span className="mk-nav-badge">{artifacts.length}</span>
                    )}
                  </button>
                  <button
                    type="button"
                    role="tab"
                    aria-selected={view === 'telemetry'}
                    className={`mk-nav-item ${view === 'telemetry' ? 'is-active' : ''}`}
                    onClick={() => setView('telemetry')}
                    title="System Telemetry"
                  >
                    <Activity size={15} aria-hidden="true" />
                    <span>Telemetry</span>
                  </button>
                </nav>
              </div>

              <div className="mk-sidebar-sessions-section">
                <div className="mk-sidebar-sessions-header">
                  <span className="mk-sidebar-subhead">Recent Sessions</span>
                  <button
                    type="button"
                    className={`mk-icon-btn ${sessionFilterPinned ? 'is-active' : ''}`}
                    onClick={() => setSessionFilterPinned((p) => !p)}
                    title={sessionFilterPinned ? 'Show all sessions' : 'Filter pinned only'}
                    aria-label={sessionFilterPinned ? 'Show all sessions' : 'Filter pinned only'}
                  >
                    <Bookmark size={13} aria-hidden="true" />
                  </button>
                </div>

                <div className="mk-sidebar-sessions-list">
                  {filteredSessions.length ? (
                    filteredSessions.map((s) => {
                      const isCurrent = s.id === currentSessionId;
                      return (
                        <div
                          key={s.id}
                          className={`mk-session-row ${isCurrent ? 'is-current' : ''}`}
                        >
                          <button
                            type="button"
                            className="mk-session-row-btn"
                            onClick={() => void loadSession(s)}
                            title={s.title}
                          >
                            <span className="mk-session-row-title">{s.title || 'Untitled'}</span>
                          </button>
                          <div className="mk-session-row-actions">
                            <button
                              type="button"
                              className={`mk-icon-btn ${s.pinned ? 'is-active' : ''}`}
                              onClick={(e) => {
                                e.stopPropagation();
                                void updateSession(s.id, { pinned: !s.pinned });
                              }}
                              title={s.pinned ? 'Unpin' : 'Pin'}
                              aria-label={s.pinned ? 'Unpin session' : 'Pin session'}
                            >
                              <Bookmark size={12} />
                            </button>
                            <button
                              type="button"
                              className="mk-icon-btn is-danger"
                              onClick={(e) => void deleteSession(s.id, e)}
                              title="Delete session"
                              aria-label="Delete session"
                            >
                              <Trash2 size={12} />
                            </button>
                          </div>
                        </div>
                      );
                    })
                  ) : (
                    <div className="p-3 text-xs text-[var(--text-muted)] text-center">
                      {sessionSearch ? 'No matching sessions' : 'No saved sessions'}
                    </div>
                  )}
                </div>
              </div>

              <div className="mk-sidebar-footer">
                <div className="mk-sidebar-status">
                  <span
                    className={`mk-dot ${
                      connection === 'connected'
                        ? 'tone-good'
                        : connection === 'connecting' || connection === 'reconnecting'
                          ? 'tone-warn'
                          : 'tone-bad'
                    }`}
                    aria-hidden="true"
                  />
                  <span className="mk-sidebar-status-text">
                    {connectionLabel(connection)}
                    {status?.system?.cpu_percent !== undefined &&
                      ` • CPU ${Math.round(status.system.cpu_percent)}%`}
                  </span>
                </div>

                <div className="mk-sidebar-footer-actions">
                  <button
                    type="button"
                    className="mk-footer-btn"
                    onClick={() => setPluginsOpen(true)}
                    title="Extensions Hub"
                    aria-label="Extensions"
                  >
                    <Puzzle size={14} aria-hidden="true" />
                    <span>Extensions</span>
                  </button>
                  <button
                    type="button"
                    className="mk-footer-btn"
                    onClick={() => setSettingsOpen(true)}
                    title="System Settings"
                    aria-label="Settings"
                  >
                    <Settings size={14} aria-hidden="true" />
                    <span>Settings</span>
                  </button>
                  <button
                    type="button"
                    className="mk-footer-btn"
                    onClick={() =>
                      void updateSettings({ theme: settings.theme === 'dark' ? 'light' : 'dark' })
                    }
                    title={`Switch to ${settings.theme === 'dark' ? 'Light' : 'Dark'} mode`}
                    aria-label="Toggle theme"
                  >
                    {settings.theme === 'dark' ? (
                      <Sun size={14} aria-hidden="true" />
                    ) : (
                      <Moon size={14} aria-hidden="true" />
                    )}
                  </button>
                </div>
              </div>
            </div>
          )}
        </aside>
      )}

      {mobileMenuOpen && (
        <div
          className="mk-rail-scrim"
          onClick={() => setMobileMenuOpen(false)}
          aria-hidden="true"
        />
      )}

      {/* ─── 2. Workbench & Dialogue Stage ─── */}
      <section className="mk-workbench">
        <main className="mk-stage">
          {/* Top Floating Precision Bar */}
          <header className="mk-stage-floating-header">
            <div className="mk-stage-float-left">
              <button
                type="button"
                className="mk-stage-float-btn mk-mobile-rail-trigger"
                onClick={() => setMobileMenuOpen((p) => !p)}
                aria-label="Toggle workspace navigation"
              >
                <Menu size={14} />
              </button>

              <div className="mk-stage-title-pill">
                <input
                  className="mk-stage-title-input"
                  value={sessionName}
                  onChange={(e) => setSessionName(e.target.value)}
                  onBlur={() => {
                    if (currentSessionId && sessionName.trim()) {
                      void updateSession(currentSessionId, { title: sessionName.trim() });
                    }
                  }}
                  onKeyDown={(e) => {
                    if (e.key === 'Enter') {
                      e.currentTarget.blur();
                    }
                  }}
                  aria-label="Session title"
                />
              </div>
            </div>

            <div className="mk-stage-float-right">
              <ModelPicker
                backends={backends}
                activeBackend={settings.active_backend}
                onSelect={(id) => void updateSettings({ active_backend: id })}
              />

              <button
                type="button"
                className="mk-stage-float-btn"
                onClick={() => void exportCurrentSession()}
                title="Export session JSON"
                aria-label="Export session JSON"
              >
                <Download size={13} aria-hidden="true" />
                <span className="hidden sm:inline">Export</span>
              </button>

              <button
                type="button"
                className="mk-stage-float-btn"
                onClick={() => void clearChat()}
                title="Clear current session"
                aria-label="Clear session"
              >
                <Trash2 size={13} aria-hidden="true" />
              </button>

              <button
                type="button"
                className="mk-stage-float-btn"
                onClick={() =>
                  void updateSettings({ theme: settings.theme === 'dark' ? 'light' : 'dark' })
                }
                title={`Switch to ${settings.theme === 'dark' ? 'Light' : 'Dark'} mode`}
                aria-label="Toggle theme"
              >
                {settings.theme === 'dark' ? <Sun size={13} /> : <Moon size={13} />}
              </button>
            </div>
          </header>

          {/* Connection State Banner (if not connected) */}
          {connection !== 'connected' && (
            <div className="mk-status-banner is-warn" role="alert">
              <div className="flex items-center gap-2">
                <AlertCircle size={14} aria-hidden="true" />
                <span>Runtime WebSocket is {connectionLabel(connection)}. Live execution is paused.</span>
              </div>
              <Button onClick={() => socket.reconnect()}>
                <span>Reconnect</span>
              </Button>
            </div>
          )}

          {/* Primary Viewport Switching */}
          {view === 'artifacts' ? (
            <ArtifactWorkspace
              artifacts={artifacts}
              onCanvas={(art) => setCanvas(art)}
              onFullscreen={(art) => setFullscreen(art)}
            />
          ) : view === 'telemetry' ? (
            <TelemetryWorkspace
              system={status?.system ?? {}}
              backends={backends}
              connectors={connectors}
              events={events}
              cache={status?.providers?.cache}
              onRefresh={refresh}
            />
          ) : (
            <>
              {/* Dialogue Scroll Stage or Studio Directive Empty Console */}
              {messages.length === 0 ? (
                <div className="mk-brief">
                  <header className="mk-brief-hero">
                    <div className="mk-brief-kicker">
                      <span className="mk-kicker-dot-live" />
                      <span className="mk-kicker-badge">Makima Autonomous Studio</span>
                      <span className="mk-kicker-sep">/</span>
                      <span className="mk-kicker-sub">Local Cognitive Runtime</span>
                    </div>
                    <h1 className="mk-brief-title">Ready for your next instruction.</h1>
                    <p className="mk-brief-subtitle">
                      High-velocity multi-agent cognitive architecture with live local tool execution,
                      vector memory, and streaming telemetry.
                    </p>
                  </header>

                  <div className="mk-starter-grid">
                    <div
                      className="mk-starter-cell"
                      onClick={() =>
                        void send('Inspect the local repository structure, active tools, and summarize codebase health.')
                      }
                      onKeyDown={(e) => {
                        if (e.key === 'Enter' || e.key === ' ') {
                          e.preventDefault();
                          void send('Inspect the local repository structure, active tools, and summarize codebase health.');
                        }
                      }}
                      role="button"
                      tabIndex={0}
                    >
                      <div className="mk-starter-cell-head">
                        <div className="mk-starter-icon-box accent-blue">
                          <Terminal size={15} />
                        </div>
                        <span className="mk-starter-tag">AUDIT</span>
                        <span className="mk-starter-name">Audit Repository Architecture</span>
                      </div>
                      <p className="mk-starter-detail">
                        Inspect local directory structure, tool registry, and connectors health.
                      </p>
                      <span className="mk-starter-arrow" aria-hidden="true">→</span>
                    </div>

                    <div
                      className="mk-starter-cell"
                      onClick={() =>
                        void send('Generate a detailed Mermaid sequence diagram explaining distributed Raft consensus.')
                      }
                      onKeyDown={(e) => {
                        if (e.key === 'Enter' || e.key === ' ') {
                          e.preventDefault();
                          void send('Generate a detailed Mermaid sequence diagram explaining distributed Raft consensus.');
                        }
                      }}
                      role="button"
                      tabIndex={0}
                    >
                      <div className="mk-starter-cell-head">
                        <div className="mk-starter-icon-box accent-purple">
                          <Layers size={15} />
                        </div>
                        <span className="mk-starter-tag">SWARM</span>
                        <span className="mk-starter-name">Consensus Architecture</span>
                      </div>
                      <p className="mk-starter-detail">
                        Render interactive Mermaid diagrams for multi-agent swarm state transitions.
                      </p>
                      <span className="mk-starter-arrow" aria-hidden="true">→</span>
                    </div>

                    <div
                      className="mk-starter-cell"
                      onClick={() =>
                        void send('Create a Python script for an interactive terminal cyberpunk game with ANSI colors.')
                      }
                      onKeyDown={(e) => {
                        if (e.key === 'Enter' || e.key === ' ') {
                          e.preventDefault();
                          void send('Create a Python script for an interactive terminal cyberpunk game with ANSI colors.');
                        }
                      }}
                      role="button"
                      tabIndex={0}
                    >
                      <div className="mk-starter-cell-head">
                        <div className="mk-starter-icon-box accent-emerald">
                          <FileText size={15} />
                        </div>
                        <span className="mk-starter-tag">CANVAS</span>
                        <span className="mk-starter-name">Python Canvas Workspace</span>
                      </div>
                      <p className="mk-starter-detail">
                        Generate clean Python code ready for split-screen live Canvas editing.
                      </p>
                      <span className="mk-starter-arrow" aria-hidden="true">→</span>
                    </div>

                    <div
                      className="mk-starter-cell"
                      onClick={() =>
                        void send('Show a comparison table and SVG chart of frontier LLM reasoning latency.')
                      }
                      onKeyDown={(e) => {
                        if (e.key === 'Enter' || e.key === ' ') {
                          e.preventDefault();
                          void send('Show a comparison table and SVG chart of frontier LLM reasoning latency.');
                        }
                      }}
                      role="button"
                      tabIndex={0}
                    >
                      <div className="mk-starter-cell-head">
                        <div className="mk-starter-icon-box accent-amber">
                          <Activity size={15} />
                        </div>
                        <span className="mk-starter-tag">METRICS</span>
                        <span className="mk-starter-name">Benchmarks &amp; SVG Plot</span>
                      </div>
                      <p className="mk-starter-detail">
                        Display sortable data tables and responsive SVG charts in conversation.
                      </p>
                      <span className="mk-starter-arrow" aria-hidden="true">→</span>
                    </div>
                  </div>

                  <footer className="mk-brief-runtime-bar">
                    <div className="mk-runtime-tag">
                      <Cpu size={13} className="mk-accent-icon" />
                      <span>CPU {status?.system?.cpu_percent !== undefined ? `${Math.round(status.system.cpu_percent)}%` : '--'}</span>
                    </div>
                    <div className="mk-runtime-tag">
                      <Gauge size={13} className="mk-accent-icon" />
                      <span>RAM {status?.system?.ram_percent !== undefined ? `${Math.round(status.system.ram_percent)}%` : '--'}</span>
                    </div>
                    <div className="mk-runtime-tag">
                      <Plug size={13} className="mk-accent-icon" />
                      <span>{backends.filter((b) => b.available).length} Backends Ready</span>
                    </div>
                    <div className="mk-runtime-tag">
                      <Layers size={13} className="mk-accent-icon" />
                      <span>{connectors.filter((c) => c.enabled).length}/{connectors.length} Connectors Active</span>
                    </div>
                  </footer>
                </div>
              ) : (
                <div
                  ref={chatScrollRef}
                  className="mk-chat-scroll"
                  onScroll={handleChatScroll}
                  aria-label="Conversation stream"
                >
                  <div className="mk-dialogue-stage">
                    {messages.map((message) => (
                      <ChatMessage
                        key={message.id}
                        message={message}
                        copied={copiedMessage === message.id}
                        onCopy={handleCopy}
                        onRetry={handleRetry}
                        onCanvas={(art) => setCanvas(art)}
                        onFullscreen={(art) => setFullscreen(art)}
                        onSelectSuggestion={handleSelectSuggestion}
                        onStop={handleStop}
                        onPermissionResponse={handlePermissionResponse}
                        onOpenAttachment={handleOpenAttachment}
                      />
                    ))}
                  </div>

                  {showScrollBottom && (
                    <button
                      type="button"
                      className="mk-jump-latest"
                      onClick={scrollToBottom}
                      aria-label="Jump to latest message"
                    >
                      <ArrowDown size={14} aria-hidden="true" />
                      <span>Jump to latest</span>
                    </button>
                  )}
                </div>
              )}

              {/* ─── Bottom Command Composer Zone ─── */}
              <div className="mk-composer-zone">
                <div className={`mk-composer ${dropActive ? 'is-drop-active' : ''}`}>
                  {dropActive && (
                    <div className="mk-composer-drop-overlay" role="status" aria-live="polite">
                      <UploadCloud size={24} className="mk-accent-icon mk-drop-icon" aria-hidden="true" />
                      <span className="mk-composer-drop-text">Drop files to attach &amp; analyze</span>
                    </div>
                  )}

                  {/* File Attachment Strip */}
                  {attachments.length > 0 && (
                    <div className="mk-attachment-strip mb-2">
                      {attachments.map((att) => (
                        <div key={att.id} className="mk-attachment-chip">
                          <button
                            type="button"
                            className="mk-attachment-chip-main"
                            onClick={() => handleOpenAttachment(att)}
                            title={`Preview ${att.name} in Canvas`}
                            aria-label={`Preview ${att.name} in Canvas`}
                          >
                            <Paperclip size={12} className="mk-accent-icon shrink-0" />
                            <span className="truncate">{att.name}</span>
                            <span className="mk-mono-meta">({formatBytes(att.size)})</span>
                            <Eye size={11} className="mk-eye-hint shrink-0" />
                          </button>
                          <button
                            type="button"
                            className="mk-attachment-chip-del"
                            onClick={(e) => {
                              e.stopPropagation();
                              setAttachments((curr) => curr.filter((item) => item.id !== att.id));
                            }}
                            aria-label={`Remove ${att.name}`}
                            title={`Remove ${att.name}`}
                          >
                            <X size={12} />
                          </button>
                        </div>
                      ))}
                    </div>
                  )}

                  <textarea
                    ref={input}
                    className="mk-composer-input"
                    value={draft}
                    onChange={(e) => {
                      setDraft(e.target.value);
                      adjustComposerHeight(e.target);
                    }}
                    onKeyDown={(e) => {
                      if (e.key === 'Enter' && !e.shiftKey) {
                        e.preventDefault();
                        void send();
                      }
                    }}
                    placeholder="Message Makima, paste code, drop files, or assign an autonomous task..."
                    rows={2}
                    aria-label="Message Makima"
                  />

                  <input
                    type="file"
                    ref={fileInput}
                    className="mk-file-input"
                    multiple
                    onChange={(e) => {
                      if (e.target.files) void addFiles(e.target.files);
                    }}
                  />

                  <div className="mk-composer-bar">
                    <div className="mk-composer-tools-left">
                      <Button
                        onClick={() => fileInput.current?.click()}
                        title="Attach files (up to 5 files, 8 MB each)"
                        aria-label="Attach files"
                      >
                        <Paperclip size={14} aria-hidden="true" />
                        <span className="hidden sm:inline">Attach</span>
                      </Button>

                      <div className="mk-thinking-select">
                        <Brain size={13} className="mk-accent-icon shrink-0" aria-hidden="true" />
                        <select
                          value={settings.thinking_mode || 'off'}
                          onChange={(e) =>
                            void updateSettings({
                              thinking_mode: e.target.value as 'off' | 'auto' | 'on',
                            })
                          }
                          aria-label="Thinking mode selector"
                        >
                          <option value="off">Thinking: Off</option>
                          <option value="auto">Thinking: Auto</option>
                          <option value="on">Thinking: Deep</option>
                        </select>
                      </div>

                      <VoiceControl
                        settings={settings}
                        onNotice={(msg) => notify(msg, 'info')}
                      />
                    </div>

                    <div className="mk-composer-tools-right">
                      {draft.trim().length > 0 && (
                        <span className="mk-composer-char-count">
                          {draft.length.toLocaleString()} chars
                        </span>
                      )}

                      <Button
                        className="mk-btn-ghost"
                        onClick={handleSurprisePrompt}
                        title="Random creative prompt"
                        aria-label="Surprise prompt"
                      >
                        <Shuffle size={13} aria-hidden="true" />
                        <span className="hidden xl:inline">Surprise prompt</span>
                      </Button>

                      {isGenerating ? (
                        <Button
                          className="is-danger"
                          onClick={() => handleStop()}
                          title="Halt active generation"
                          aria-label="Stop generation"
                        >
                          <Square size={13} aria-hidden="true" />
                          <span>Stop</span>
                        </Button>
                      ) : (
                        <Button
                          className={`is-primary mk-composer-send-btn ${connection !== 'connected' ? 'is-offline' : ''}`}
                          disabled={!canSend}
                          onClick={() => void send()}
                          title={
                            connection === 'connected'
                              ? 'Send prompt to Makima (Enter)'
                              : 'Backend runtime is offline — run "python -m makima" to connect'
                          }
                          aria-label="Send prompt"
                        >
                          <ArrowUpRight size={15} aria-hidden="true" />
                          <span>Execute</span>
                        </Button>
                      )}
                    </div>
                  </div>
                </div>

                <div className="mk-disclaimer">
                  <span className="mk-disclaimer-kbd hidden sm:inline">↵ to send · ⇧↵ for newline · </span>
                  <span>
                    Makima executes local tools and commands under your supervision. Review sensitive operations.
                  </span>
                </div>
              </div>
            </>
          )}
        </main>

        {/* ─── 3. Right Workspace Drawers (Canvas & Fullscreen) ─── */}
        {canvas && (
          <CanvasPanel
            artifact={canvas}
            onClose={() => setCanvas(null)}
            onFullscreen={(art) => setFullscreen(art)}
            onUpdateArtifact={handleUpdateArtifact}
            onAskMakima={handleAskMakimaInCanvas}
          />
        )}
      </section>

      {/* ─── 4. Fullscreen Artifact Inspector ─── */}
      {fullscreen && (
        <FullscreenArtifact
          artifact={fullscreen}
          onClose={() => setFullscreen(null)}
        />
      )}

      {/* ─── 5. Modals & Command Palettes ─── */}
      {settingsOpen && (
        <SettingsModal
          tab={tab}
          setTab={setTab}
          settings={settings}
          backends={backends}
          connectors={connectors}
          tools={tools}
          debugEvents={events}
          apiError={apiError}
          onClose={() => setSettingsOpen(false)}
          onRefresh={refresh}
          onSettingsChange={updateSettings}
          onConnectorChange={updateConnector}
          onConnectorCheck={checkConnector}
          onConnectorConfigure={configureConnector}
          onConnectorDisconnect={disconnectConnector}
          onToolChange={updateTool}
          onToolCheck={checkTool}
          onReset={reset}
        />
      )}

      {pluginsOpen && (
        <PluginsModal
          isOpen={pluginsOpen}
          onClose={() => setPluginsOpen(false)}
          onToolsUpdated={refresh}
        />
      )}

      {/* Session Drawer */}
      {sessionDrawerOpen && (
        <div
          className="mk-drawer-backdrop"
          onClick={() => setSessionDrawerOpen(false)}
          role="dialog"
          aria-modal="true"
        >
          <div
            className="mk-session-drawer"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="mk-drawer-head">
              <h2>Session History</h2>
              <button
                type="button"
                className="mk-icon-btn"
                onClick={() => setSessionDrawerOpen(false)}
                aria-label="Close session drawer"
              >
                <X size={15} />
              </button>
            </div>
            <div className="mk-drawer-controls">
              <input
                ref={sessionSearchInputRef}
                value={sessionSearch}
                onChange={(e) => {
                  setSessionSearch(e.target.value);
                  void refreshSessions(e.target.value);
                }}
                placeholder="Search sessions..."
              />
            </div>
            <div className="mk-drawer-list">
              {filteredSessions.map((s) => (
                <div
                  key={s.id}
                  className={`mk-drawer-item ${s.id === currentSessionId ? 'is-current' : ''}`}
                  onClick={() => void loadSession(s)}
                >
                  <div className="mk-drawer-item-main">
                    <strong>{s.title || 'Untitled'}</strong>
                    <small>{new Date(s.updated_at).toLocaleDateString()}</small>
                  </div>
                  <div className="mk-drawer-item-actions">
                    <button
                      type="button"
                      className="mk-icon-btn is-danger"
                      onClick={(e) => void deleteSession(s.id, e)}
                    >
                      <Trash2 size={13} />
                    </button>
                  </div>
                </div>
              ))}
            </div>
          </div>
        </div>
      )}

      {/* Floating System Toast */}
      {toast && (
        <div className={`mk-toast tone-${toast.tone}`} role="status">
          <span className="mk-toast-icon">
            {toast.tone === 'success' ? (
              <Check size={14} />
            ) : toast.tone === 'error' ? (
              <AlertCircle size={14} />
            ) : (
              <Info size={14} />
            )}
          </span>
          <span>{toast.message}</span>
        </div>
      )}

      {/* Brand Quip Easter Egg Toast */}
      {brandQuip && (
        <div className="mk-toast tone-info" role="status">
          <Sparkles size={14} className="mk-accent-icon" />
          <span>{brandQuip}</span>
        </div>
      )}
    </div>
  );
}

export default App;
