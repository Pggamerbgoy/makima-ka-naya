/**
 * Wire contract with the Makima backend.
 * Source of truth: makima/api/app.py, ws.py, voice_ws.py, sessions.py (and tests/test_api_ui_contract.py).
 * Do NOT add fields the server does not send. Spec: UI_SPEC.md section 7.
 *
 * Timestamp units differ:
 *   - Session/message `created_at` / `updated_at`: epoch SECONDS (float). Multiply by 1000 for Date.
 *   - ExecutionStep `timestamp` / `durationMs`, WS `duration_ms`, `latency_ms`: milliseconds.
 */

// ---------- Artifacts ----------
export type ArtifactKind =
  | 'markdown' | 'image' | 'video' | 'audio' | 'chart' | 'diagram' | 'table'
  | 'code' | 'html' | 'document' | 'diff' | 'log' | 'json' | 'pdf';

export interface Artifact {
  id: string;
  kind: ArtifactKind;
  title?: string;
  mime_type?: string;
  content?: string;
  url?: string;
  language?: string;
  data?: unknown;
  downloadable?: boolean;
  metadata?: Record<string, unknown>;
}

// ---------- Execution trace ----------
export type StepStatus = 'running' | 'completed' | 'failed' | 'awaiting_approval';

export interface ExecutionStep {
  id: string;
  type: 'tool' | 'thought' | 'status';
  name?: string;
  stage?: string;
  arguments?: Record<string, unknown> | string;
  result?: unknown;
  status: StepStatus;
  permission_id?: string;
  error?: string;
  timestamp?: number; // ms
  durationMs?: number; // ms
}

// ---------- Sessions ----------
export interface SessionSummary {
  id: string;
  title: string;
  project_id?: string | null;
  active_backend: string;
  pinned: boolean;
  archived: boolean;
  created_at: number; // seconds
  updated_at: number; // seconds
  message_count: number;
  preview: string; // last message content, may be long - clamp in UI
}

export interface SessionMessageMetadata {
  model?: string;
  finish_reason?: string;
  latency_ms?: number;
  suggestions?: string[];
  tool_trace?: string[];
  steps?: ExecutionStep[];
  artifacts?: Artifact[];
  attachments?: Array<{ id?: string; name: string; mime_type?: string; size?: number }>;
  error?: string;
  cancelled?: boolean;
  superseded?: boolean;
  operation?: string;
  [key: string]: unknown;
}

export interface SessionMessage {
  id: string;
  role: 'user' | 'assistant' | 'system';
  content: string;
  parent_message_id?: string | null;
  variant_id?: string | null;
  metadata: SessionMessageMetadata; // already JSON-parsed by the server
  created_at: number; // seconds
}

export interface Session extends SessionSummary {
  messages: SessionMessage[];
}

export interface SessionPatch {
  title?: string;
  project_id?: string;
  active_backend?: string;
  pinned?: boolean;
  archived?: boolean;
}

// ---------- Settings (POST /api/settings validates ranges; unknown theme -> 422) ----------
export type ThinkingMode = 'off' | 'auto' | 'on';

export interface UiSettings {
  theme: 'dark' | 'light';
  persona: string;
  active_backend: string; // '' = automatic routing
  language: 'en' | 'hi' | 'auto';
  max_turns: number; // 1..100
  temperature: number; // 0..2
  response_density: 'compact' | 'balanced' | 'detailed';
  local_session_persistence: boolean;
  read_aloud: boolean;
  wake_word_enabled: boolean;
  jarvis_mode: boolean;
  wake_words: string[];
  followup_window_s: number; // 1..30
  auto_listen_on_start: boolean;
  voice_name: string; // <= 64 chars
  voice_model: string; // <= 128 chars
  voice_speed: number; // 0.5..2
  ws_url: string; // <= 512 chars
  system_prompt: string; // <= 8000 chars
  thinking_mode: ThinkingMode;
}

// ---------- Status / providers ----------
export interface Backend {
  id: string;
  model: string;
  adapter: string;
  available: boolean;
  status: string;
  quota_exhausted?: boolean;
  circuit_breaker?: string;
  latency_tier?: string;
  latency_ms?: number;
  cache_strategy?: string;
}

export interface SystemStatus {
  status: string;
  system: Record<string, number>; // includes cpu_percent, ram_percent when available
  providers: {
    configured_backends: number;
    backends: Record<string, Backend>;
    cache?: {
      total_requests: number;
      cache_hits: number;
      cache_hit_rate: number;
      total_prompt_tokens: number;
      total_cached_tokens: number;
      estimated_token_savings_pct: number;
    };
  };
  settings: UiSettings;
}

// ---------- Connectors / tools / plugins ----------
export interface Connector {
  id: string;
  name?: string;
  category?: string;
  auth_type?: string;
  enabled: boolean;
  configured?: boolean;
  health: string; // e.g. ready | not_configured | checking | disabled | error
  description: string;
  detail?: string;
  last_checked?: number | null;
  supported?: boolean;
}

export interface ToolInfo {
  type: string;
  function?: { name: string; description?: string };
  enabled: boolean;
  category: string;
  is_destructive: boolean;
  live: boolean;
  source?: string;
  status?: string;
}

export interface PluginItem {
  id: string;
  name: string;
  kind: string;
  enabled: boolean;
  trusted: boolean;
  description: string;
  icon?: string;
  version?: string;
  author?: string;
  homepage?: string;
  spec_url?: string;
  base_url?: string;
  auth_type?: string;
  auth_configured?: boolean;
  tools_count: number;
  health: string;
  last_error?: string;
}

export interface PluginCatalogItem {
  id: string;
  name: string;
  category: string;
  kind: string;
  description: string;
  icon?: string;
  author?: string;
  homepage?: string;
  auth_type: string;
  auth_hint?: string;
  spec_url?: string;
  base_url?: string;
  spec_raw?: Record<string, unknown>;
  command?: string;
  args?: string[];
}

export interface DiscoveryEndpoint {
  path: string;
  method: string;
  operation_id: string;
  summary: string;
  parameters_count: number;
}

export interface DiscoveryResult {
  ok: boolean;
  source_url: string;
  plugin_type: string;
  name: string;
  description: string;
  icon?: string;
  spec_url?: string;
  spec_raw?: Record<string, unknown>;
  base_url?: string;
  auth_type: string;
  auth_header_name?: string;
  endpoints: DiscoveryEndpoint[];
  endpoints_count: number;
  error?: string;
}

export interface VoiceCapabilities {
  model: string;
  server_ready: boolean;
  voices: string[];
  input_sample_rate_hz: number;
  output_sample_rate_hz: number;
  credentials_exposed: boolean;
  live_models?: Array<{
    id: string;
    name: string;
    description?: string;
    input_token_limit?: number;
    output_token_limit?: number;
  }>;
}
