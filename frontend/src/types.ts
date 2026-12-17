export type Direction = 'rx_clearcom' | 'tx_laon' | 'internal';
export type InputPreset = 'intercom' | 'speech_music' | 'clean';
export type RoutingMode = 'local_only' | 'online_first' | 'local_first';
export type DisplayMode = 'both' | 'trans_first' | 'trans_only' | 'orig_only';
export type ViewTab = 'timeline' | 'columns' | 'groups' | 'conversation' | 'dm' | 'settings';

export interface DirectMessage {
  id: string;
  timestamp_ms: number;
  timecode: string;
  sender: string;
  recipient: string;
  text: string;
  translated: string;
  target_lang: string;
  engine: string;
}

export interface ChannelConfig {
  id: string;
  index: number;
  name: string;
  short_label: string;
  color: string;
  direction: Direction;
  physical_input: number | null;
  enabled: boolean;
  muted: boolean;
  preset: InputPreset;
  source_lang: string;
  target_langs: string[];
  gain_db: number;
  vad_threshold: number;
  group_ids: string[];
}

export interface GroupConfig {
  id: string;
  name: string;
  color: string;
  description: string;
}

export interface GlossaryEntry {
  id: string;
  wrong: string;
  correct: string;
  is_regex: boolean;
  emoji: string;
  boost_stt: boolean;
  note: string;
}

export interface OSCTarget {
  id: string;
  name: string;
  host: string;
  port: number;
  address: string;
  args: unknown[];
  enabled: boolean;
}

export interface MIDITarget {
  id: string;
  name: string;
  port_name: string;
  msg_type: 'note_on' | 'control_change' | 'program_change';
  channel: number;
  note_or_cc: number;
  value: number;
  enabled: boolean;
}

export interface AutomationRule {
  id: string;
  name: string;
  pattern: string;
  is_regex: boolean;
  enabled: boolean;
  channel_ids: string[];
  group_ids: string[];
  cooldown_sec: number;
  highlight_color: string;
  emoji: string;
  cue_state: 'STANDBY' | 'READY' | 'GO' | 'HOLD' | 'CLEAR' | null;
  trigger_call: boolean;
  call_target: string;
  osc_target_ids: string[];
  midi_target_ids: string[];
}

export interface AppConfig {
  session_name: string;
  channels: ChannelConfig[];
  groups: GroupConfig[];
  glossary: GlossaryEntry[];
  osc_targets: OSCTarget[];
  midi_targets: MIDITarget[];
  rules: AutomationRule[];
  ai: {
    routing_mode: RoutingMode;
    local_stt_model: string;
    local_llm_model: string;
    cloud_stt_provider: 'none' | 'openai' | 'deepgram' | 'gemini';
    cloud_translator_provider: 'none' | 'openai' | 'gemini' | 'deepl';
    openai_api_key: string;
    gemini_api_key: string;
    deepgram_api_key: string;
    deepl_api_key: string;
    fallback_timeout_sec: number;
    enable_draft_streaming: boolean;
    default_target_langs: string[];
  };
  audio: {
    input_device_index: number | null;
    input_device_name: string;
    operator_mic_device_index: number | null;
    operator_mic_device_name: string;
    operator_mic_input_channel: number;
    sample_rate: number;
    max_channels: number;
    echo_suppression_enabled: boolean;
    echo_window_ms: number;
    echo_ratio_threshold: number;
    overlap_detection_enabled: boolean;
    ram_replay_enabled: boolean;
    ram_replay_seconds: number;
    silence_finalize_ms: number;
    max_utterance_sec: number;
  };
  control: {
    osc_inbound_enabled: boolean;
    osc_inbound_port: number;
    midi_inbound_enabled: boolean;
    midi_inbound_port: string;
    mdns_enabled: boolean;
    mdns_name: string;
    server_port: number;
    operator_password: string;
    viewer_pin: string;
  };
}

export interface TimelineEvent {
  id: string;
  timestamp_ms: number;
  timecode: string;
  type: 'transcript' | 'chat' | 'call' | 'system_trigger' | 'marker';
  channel_id: string | null;
  channel_name: string;
  channel_color: string;
  direction: string | null;
  group_ids: string[];
  sender: string;
  status: 'draft' | 'final';
  overlap_detected: boolean;
  source_lang: string;
  original_text: string;
  corrected_text: string;
  translations: Record<string, string>;
  matched_keywords: string[];
  highlight_color: string | null;
  emojis: string[];
  cue_state: string | null;
  triggered_actions: string[];
  replay_clip_id: string | null;
  engine_used: string;
  latency_ms: number;
  call_id: string | null;
  call_target: string | null;
  call_acks: Record<string, number>;
}

export interface MeterInfo {
  db: number;
  rms: number;
  speaking: boolean;
  suppressed: boolean;
}

export interface ActionLogEntry {
  id: string;
  timecode: string;
  kind: string;
  name: string;
  detail: string;
  ok: boolean;
}

export interface ViewerInfo {
  id: string;
  name: string;
  role: string;
  mode: string;
  ip: string;
  is_local?: boolean;
  connected_ms: number;
}

export interface CueStatus {
  state: string | null;
  label: string;
  channel: string;
  updated_ms: number;
}

export interface SystemStatus {
  host_os?: 'macos' | 'windows' | 'linux';
  host_label?: string;
  local_ai_engine?: 'mlx' | 'faster-whisper' | string;
  lan_ip: string;
  lan_url: string;
  mdns_url: string | null;
  audio: {
    running: boolean;
    device: { name?: string; opened_channels?: number; max_input_channels?: number; native_samplerate?: number; sample_rate?: number };
    error: string | null;
    active_channels: number;
    operator_mic_running?: boolean;
    operator_mic_device?: { name?: string; channel?: number; native_samplerate?: number; sample_rate?: number };
    operator_mic_error?: string | null;
  };
  simulator_running: boolean;
  ring_buffer: { enabled: boolean; clip_count: number; ram_kb: number };
  ai: {
    routing_mode: string;
    local_stt: { status: string; loaded_model: string | null; progress?: number; message?: string; backend?: string; error: string | null };
    local_translator: { status: string; loaded_model: string | null; progress?: number; message?: string; backend?: string; error: string | null };
    mlx_queue?: { busy: boolean; active_task: string; queued: number; completed: number; dropped_drafts: number };
    cloud_stt_provider: string;
    cloud_translator_provider: string;
    online_stt_healthy: boolean;
    online_translator_healthy: boolean;
    last_cloud_error: string | null;
  };
  osc: { inbound_running: boolean; inbound_port: number | null; error: string | null };
  midi_ports: { inputs: string[]; outputs: string[] };
  cue: CueStatus;
  dm_isol?: { sender: string; recipient: string; target_lang: string; auto_started_mic?: boolean } | null;
  tunnel?: { installed: boolean; state: 'stopped' | 'starting' | 'running' | 'error'; public_url: string | null; error: string | null };
  viewers: ViewerInfo[];
}

export interface AudioDevice {
  index: number;
  name: string;
  max_input_channels: number;
  default_samplerate: number;
  is_default: boolean;
}
