import React, { useEffect, useState } from 'react';
import {
  BookOpen,
  Cpu,
  Download,
  HardDrive,
  Layers,
  Plus,
  Radio,
  Save,
  Sliders,
  Trash2,
  Zap,
} from 'lucide-react';
import {
  AppConfig,
  AudioDevice,
  AutomationRule,
  Direction,
  GlossaryEntry,
  GroupConfig,
  InputPreset,
  MIDITarget,
  OSCTarget,
  RoutingMode,
  SystemStatus,
} from '../types';

interface Props {
  config: AppConfig;
  status: SystemStatus | null;
  operatorToken: string;
  onSaveConfig: (cfg: AppConfig) => Promise<void>;
  onRefreshStatus: () => Promise<void>;
}

const TARGET_LANG_OPTIONS = ['ko', 'en', 'ja', 'zh'];

export const SettingsView: React.FC<Props> = ({ config, status, operatorToken, onSaveConfig, onRefreshStatus }) => {
  const [draft, setDraft] = useState<AppConfig>(config);
  const [devices, setDevices] = useState<AudioDevice[]>([]);
  const [saving, setSaving] = useState(false);
  const [notice, setNotice] = useState('');
  const [preloadFinishedMsg, setPreloadFinishedMsg] = useState('');
  const wasLoadingRef = React.useRef(false);

  const sttInfo = status?.ai.local_stt;
  const transInfo = status?.ai.local_translator;
  const isAiLoadingNow = sttInfo?.status === 'loading' || transInfo?.status === 'loading';

  useEffect(() => {
    if (isAiLoadingNow) {
      wasLoadingRef.current = true;
      setPreloadFinishedMsg('');
    } else if (wasLoadingRef.current) {
      wasLoadingRef.current = false;
      if (sttInfo?.status === 'ready' && transInfo?.status === 'ready') {
        setPreloadFinishedMsg('✅ 로컬 AI 모델(STT + 번역) 다운로드 및 로드가 모두 완료되었습니다!');
      } else if (sttInfo?.status === 'ready') {
        setPreloadFinishedMsg('✅ STT 모델 준비 완료! (번역은 Ollama 또는 클라우드 API를 확인하세요)');
      } else if (sttInfo?.status === 'error' || transInfo?.status === 'error') {
        setPreloadFinishedMsg('');
      }
    }
  }, [isAiLoadingNow, sttInfo?.status, transInfo?.status]);

  const authHeaders = (json = false): Record<string, string> => {
    const h: Record<string, string> = {};
    if (json) h['Content-Type'] = 'application/json';
    if (operatorToken) h['X-Operator-Token'] = operatorToken;
    return h;
  };

  useEffect(() => {
    setDraft(config);
  }, [config]);

  useEffect(() => {
    fetch('/api/audio/devices', { headers: authHeaders() })
      .then((r) => (r.ok ? r.json() : { devices: [] }))
      .then((d) => setDevices(d.devices || []))
      .catch(() => {});
  }, [operatorToken]);

  const flash = (msg: string) => {
    setNotice(msg);
    setTimeout(() => setNotice(''), 3500);
  };

  const isWindows = status?.host_os === 'windows';
  const isMac = !isWindows && (status?.host_os ?? 'macos') === 'macos';
  const isMlx = status?.local_ai_engine ? status.local_ai_engine === 'mlx' : isMac;
  const hostLabel = status?.host_label || (isWindows ? 'Windows' : 'Mac');

  const handleSave = async () => {
    setSaving(true);
    try {
      await onSaveConfig(draft);
      flash('설정이 저장되었고 연결된 모든 클라이언트에 즉시 반영되었습니다.');
    } catch (err) {
      flash(err instanceof Error ? err.message : '설정 저장 실패 (오퍼레이터 권한을 확인하세요)');
    } finally {
      setSaving(false);
    }
  };

  const handlePreloadAI = async () => {
    setPreloadFinishedMsg('');
    const res = await fetch('/api/ai/preload', {
      method: 'POST',
      headers: authHeaders(true),
      body: JSON.stringify({
        load_stt: true,
        load_translator: true,
        stt_model: draft.ai.local_stt_model,
        llm_model: draft.ai.local_llm_model,
      }),
    });
    if (!res.ok) {
      flash('권한이 없거나 모델 로드 요청에 실패했습니다.');
      return;
    }
    flash(
      isMlx
        ? 'Apple Silicon 로컬 AI 모델(mlx-whisper + mlx-lm) 백그라운드 로드를 시작했습니다.'
        : '로컬 AI 모델(faster-whisper + Ollama) 백그라운드 로드 및 연결 확인을 시작했습니다.'
    );
    setTimeout(onRefreshStatus, 1500);
  };

  const handleExpand = async (count: number) => {
    const res = await fetch(`/api/channels/expand/${count}`, { method: 'POST', headers: authHeaders() });
    if (!res.ok) {
      flash('채널 수 변경 권한이 없습니다.');
      return;
    }
    const half = Math.floor(count / 2);
    flash(`인터콤 채널을 ${half}×${half} (${count}ch) 구성으로 변경했습니다.`);
  };

  const testOSC = async (target: OSCTarget) => {
    const r = await fetch('/api/osc/test-direct', {
      method: 'POST',
      headers: authHeaders(true),
      body: JSON.stringify(target),
    });
    const d = await r.json().catch(() => ({}));
    flash(d.detail || (r.ok && d.ok ? 'OSC 전송 성공' : 'OSC 전송 실패'));
  };

  const testMIDI = async (target: MIDITarget) => {
    const r = await fetch('/api/midi/test-direct', {
      method: 'POST',
      headers: authHeaders(true),
      body: JSON.stringify(target),
    });
    const d = await r.json().catch(() => ({}));
    flash(d.detail || (r.ok && d.ok ? 'MIDI 전송 성공' : 'MIDI 전송 실패'));
  };

  const addMIDI = () => {
    const m: MIDITarget = {
      id: `midi_${Date.now()}`,
      name: 'New MIDI Cue',
      port_name: status?.midi_ports.outputs[0] || '',
      msg_type: 'note_on',
      channel: 0,
      note_or_cc: 60,
      value: 127,
      enabled: true,
    };
    setDraft({ ...draft, midi_targets: [...draft.midi_targets, m] });
  };

  const deleteGroup = (groupId: string) => {
    setDraft({
      ...draft,
      groups: draft.groups.filter((g) => g.id !== groupId),
      channels: draft.channels.map((c) => ({ ...c, group_ids: c.group_ids.filter((id) => id !== groupId) })),
      rules: draft.rules.map((r) => ({ ...r, group_ids: r.group_ids.filter((id) => id !== groupId) })),
    });
  };

  const addGroup = () => {
    const grp: GroupConfig = {
      id: `grp_${Date.now()}`,
      name: '새 채널 그룹',
      color: '#38bdf8',
      description: '',
    };
    setDraft({ ...draft, groups: [...draft.groups, grp] });
  };

  const toggleListValue = (list: string[], val: string): string[] =>
    list.includes(val) ? list.filter((x) => x !== val) : [...list, val];

  const addGlossary = () => {
    const entry: GlossaryEntry = {
      id: `gls_${Date.now()}`,
      wrong: '',
      correct: '',
      is_regex: false,
      emoji: '',
      boost_stt: true,
      note: '',
    };
    setDraft({ ...draft, glossary: [...draft.glossary, entry] });
  };

  const addRule = () => {
    const rule: AutomationRule = {
      id: `rule_${Date.now()}`,
      name: '새 키워드 규칙',
      pattern: 'cue, ready',
      is_regex: false,
      enabled: true,
      channel_ids: [],
      group_ids: [],
      cooldown_sec: 2.0,
      highlight_color: '#f59e0b',
      emoji: '⚡',
      cue_state: null,
      trigger_call: false,
      call_target: 'ALL',
      osc_target_ids: [],
      midi_target_ids: [],
    };
    setDraft({ ...draft, rules: [...draft.rules, rule] });
  };

  const addOSC = () => {
    const t: OSCTarget = {
      id: `osc_${Date.now()}`,
      name: 'New OSC Target',
      host: '127.0.0.1',
      port: 8000,
      address: '/custom/trigger',
      args: [1],
      enabled: true,
    };
    setDraft({ ...draft, osc_targets: [...draft.osc_targets, t] });
  };

  const intercomCount = draft.channels.filter((c) => c.id !== 'ch_op_mic').length;
  const isAiLoading = status?.ai.local_stt.status === 'loading' || status?.ai.local_translator.status === 'loading';

  return (
    <div className="settings-scroll">
      <div className="settings-sticky-bar">
        <div>
          <h2 style={{ fontSize: 18 }}>CommsHub 시스템 설정 — Live Intercom AI & Show Control</h2>
          <div style={{ fontSize: 12, color: 'var(--text-2)', marginTop: 3 }}>
            {hostLabel} 메인 서버 설정 (저장 시 연결된 모든 LAN·모바일·외부 웹 뷰어에 실시간 동기화)
          </div>
        </div>
        <div style={{ display: 'flex', gap: 8, alignItems: 'center' }}>
          {notice && <span className="pill tx">{notice}</span>}
          <button className="btn primary" onClick={handleSave} disabled={saving}>
            <Save size={14} /> {saving ? '저장 중...' : '전체 설정 저장'}
          </button>
        </div>
      </div>

      {/* 1. Local On-Device AI + Online Hybrid */}
      <div className="settings-card">
        <h3>
          <Cpu size={16} color="#38bdf8" />{' '}
          {isMlx ? '내장 AI 엔진 (Apple Silicon MLX) & 온라인 하이브리드' : '내장 AI 엔진 (faster-whisper + Ollama) & 온라인 하이브리드'}
        </h3>
        <div className="grid-3">
          <div className="field">
            <label>AI 라우팅 모드</label>
            <select
              className="select"
              value={draft.ai.routing_mode}
              onChange={(e) => setDraft({ ...draft, ai: { ...draft.ai, routing_mode: e.target.value as RoutingMode } })}
            >
              <option value="local_only">로컬 전용 (API 키 불필요 / 100% 오프라인)</option>
              <option value="online_first">온라인 우선 → 장애 시 로컬 자동 폴백</option>
              <option value="local_first">로컬 우선 → 미준비/장애 시 온라인 폴백</option>
            </select>
          </div>
          <div className="field">
            <label>{isMlx ? '내장 STT 모델 (mlx-whisper)' : '내장 STT 모델 (faster-whisper CUDA/CPU)'}</label>
            <select
              className="select"
              value={draft.ai.local_stt_model}
              onChange={(e) => setDraft({ ...draft, ai: { ...draft.ai, local_stt_model: e.target.value } })}
            >
              <option value="mlx-community/whisper-large-v3-turbo">
                {isMlx ? 'whisper-large-v3-turbo (권장 · 초고속/고정확)' : 'large-v3-turbo (GPU 권장 · 초고속/고정확)'}
              </option>
              <option value="mlx-community/whisper-medium-mlx">
                {isMlx ? 'whisper-medium-mlx (경량)' : 'medium (중간 · CPU/저사양 GPU)'}
              </option>
              <option value="mlx-community/whisper-small-mlx">
                {isMlx ? 'whisper-small-mlx (초경량)' : 'small (초경량 · CPU 전용 권장)'}
              </option>
            </select>
          </div>
          <div className="field">
            <label>{isMlx ? '내장 번역 모델 (mlx-lm)' : '내장 번역 모델 (로컬 Ollama)'}</label>
            <select
              className="select"
              value={draft.ai.local_llm_model}
              onChange={(e) => setDraft({ ...draft, ai: { ...draft.ai, local_llm_model: e.target.value } })}
            >
              <option value="mlx-community/Qwen3.5-4B-MLX-4bit">
                {isMlx ? 'Qwen3.5-4B 4bit (~2.5GB · 기본 권장 · 초저지연)' : 'qwen3.5:4b (Ollama · 기본 권장 · 초저지연)'}
              </option>
              <option value="mlx-community/translategemma-4b-it-4bit">
                {isMlx ? 'TranslateGemma 4B 4bit (~2GB · 번역 전용 초고속)' : 'translategemma:4b (Ollama · 번역 전용 초고속)'}
              </option>
              <option value="mlx-community/gemma-4-e4b-it-4bit">
                {isMlx ? 'Gemma 4 E4B 4bit (~5GB · 최신 경량)' : 'gemma4:e4b (Ollama · 최신 경량)'}
              </option>
              <option value="mlx-community/Qwen3.5-9B-MLX-4bit">
                {isMlx ? 'Qwen3.5-9B 4bit (~5.6GB · 고정밀 번역)' : 'qwen3.5:9b (Ollama · 고정밀 번역)'}
              </option>
              <option value="mlx-community/gemma-4-12B-it-4bit">
                {isMlx ? 'Gemma 4 12B 4bit (~7GB · 고정밀 최신)' : 'gemma4:12b (Ollama · 고정밀 최신)'}
              </option>
              <option value="mlx-community/gemma-4-26b-a4b-it-4bit">
                {isMlx ? 'Gemma 4 26B-A4B MoE 4bit (~14.4GB · 24GB+ Mac 최고품질)' : 'gemma4:26b (Ollama · 24GB+ 최고품질)'}
              </option>
              {![
                'mlx-community/Qwen3.5-4B-MLX-4bit',
                'mlx-community/translategemma-4b-it-4bit',
                'mlx-community/gemma-4-e4b-it-4bit',
                'mlx-community/Qwen3.5-9B-MLX-4bit',
                'mlx-community/gemma-4-12B-it-4bit',
                'mlx-community/gemma-4-26b-a4b-it-4bit',
              ].includes(draft.ai.local_llm_model) && (
                <option value={draft.ai.local_llm_model}>
                  {draft.ai.local_llm_model} (기존 설정)
                </option>
              )}
            </select>
          </div>
        </div>

        <div style={{ display: 'flex', flexDirection: 'column', gap: 10, background: 'var(--bg-0)', padding: '12px 14px', borderRadius: 8, border: '1px solid var(--border)' }}>
          <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap', gap: 10 }}>
            <div style={{ display: 'flex', gap: 12, fontSize: 12, flexWrap: 'wrap', alignItems: 'center' }}>
              <span>
                내장 STT:{' '}
                <strong style={{ color: sttInfo?.status === 'ready' ? '#22c55e' : sttInfo?.status === 'error' ? '#ef4444' : '#f59e0b' }}>
                  {sttInfo?.status === 'ready' ? '준비 완료 ✓' : sttInfo?.status === 'loading' ? `로드 중 ${sttInfo?.progress ?? 0}%` : sttInfo?.status || 'idle'}
                </strong>
              </span>
              <span>
                내장 번역:{' '}
                <strong style={{ color: transInfo?.status === 'ready' ? '#22c55e' : transInfo?.status === 'error' ? '#ef4444' : '#f59e0b' }}>
                  {transInfo?.status === 'ready' ? '준비 완료 ✓' : transInfo?.status === 'loading' ? `로드 중 ${transInfo?.progress ?? 0}%` : transInfo?.status || 'idle'}
                </strong>
              </span>
              {status?.ai.mlx_queue && (
                <span style={{ fontFamily: 'var(--mono)', color: 'var(--text-2)' }}>
                  AI 큐: {status.ai.mlx_queue.active_task} (대기 {status.ai.mlx_queue.queued} · 스킵 Draft {status.ai.mlx_queue.dropped_drafts})
                </span>
              )}
            </div>
            <button className="btn success" onClick={handlePreloadAI} disabled={isAiLoading}>
              <Download size={14} />{' '}
              {isAiLoading
                ? '모델 다운로드 / 로드 중...'
                : isMlx
                  ? '로컬 AI 모델 로드 / 최초 다운로드'
                  : '로컬 AI 모델 로드 / Ollama 연결 확인'}
            </button>
          </div>

          {(sttInfo?.status === 'loading' || transInfo?.status === 'loading' || (sttInfo?.progress ?? 0) > 0 || (transInfo?.progress ?? 0) > 0) && (
            <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(240px, 1fr))', gap: 10 }}>
              {[
                { label: 'STT 모델', info: sttInfo, color: '#38bdf8' },
                { label: '번역 모델', info: transInfo, color: '#10b981' },
              ].map(({ label, info, color }) => {
                const pct = info?.status === 'ready' ? 100 : info?.progress ?? 0;
                const barColor = info?.status === 'ready' ? '#22c55e' : info?.status === 'error' ? '#ef4444' : color;
                return (
                  <div key={label} style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
                    <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: 11, color: 'var(--text-1)' }}>
                      <span>
                        <strong>{label}</strong>{' '}
                        <span style={{ color: 'var(--text-2)' }}>{info?.message || (info?.status === 'ready' ? '준비 완료' : '대기 중')}</span>
                      </span>
                      <span style={{ fontFamily: 'var(--mono)', fontWeight: 700, color: barColor }}>{pct}%</span>
                    </div>
                    <div style={{ height: 7, background: 'var(--bg-2)', borderRadius: 999, overflow: 'hidden' }}>
                      <div
                        style={{
                          width: `${pct}%`,
                          height: '100%',
                          background: barColor,
                          transition: 'width 0.25s ease',
                        }}
                      />
                    </div>
                  </div>
                );
              })}
            </div>
          )}

          {preloadFinishedMsg && (
            <div style={{ fontSize: 12, fontWeight: 700, color: '#86efac', background: 'rgba(34,197,94,0.14)', border: '1px solid rgba(34,197,94,0.4)', borderRadius: 6, padding: '7px 10px' }}>
              {preloadFinishedMsg}
            </div>
          )}
        </div>
        {(status?.ai.local_stt.error || status?.ai.local_translator.error) && (
          <div style={{ fontSize: 11, color: '#fca5a5', background: 'rgba(239,68,68,0.12)', border: '1px solid rgba(239,68,68,0.35)', borderRadius: 6, padding: '6px 10px', fontFamily: 'var(--mono)' }}>
            {status?.ai.local_stt.error && <div>STT: {status.ai.local_stt.error}</div>}
            {status?.ai.local_translator.error && <div>번역: {status.ai.local_translator.error}</div>}
          </div>
        )}

        <div className="grid-2">
          <div className="field">
            <label>온라인 STT 제공자 (선택)</label>
            <select
              className="select"
              value={draft.ai.cloud_stt_provider}
              onChange={(e) => setDraft({ ...draft, ai: { ...draft.ai, cloud_stt_provider: e.target.value as AppConfig['ai']['cloud_stt_provider'] } })}
            >
              <option value="none">사용 안 함 (로컬 내장 사용)</option>
              <option value="deepgram">Deepgram Nova-3</option>
              <option value="openai">OpenAI gpt-4o-mini-transcribe</option>
              <option value="gemini">Google Gemini 2.5 Flash</option>
            </select>
          </div>
          <div className="field">
            <label>온라인 번역 제공자 (선택)</label>
            <select
              className="select"
              value={draft.ai.cloud_translator_provider}
              onChange={(e) => setDraft({ ...draft, ai: { ...draft.ai, cloud_translator_provider: e.target.value as AppConfig['ai']['cloud_translator_provider'] } })}
            >
              <option value="none">사용 안 함 (로컬 내장 사용)</option>
              <option value="gemini">Google Gemini 2.5 Flash</option>
              <option value="openai">OpenAI GPT-4o-mini</option>
              <option value="deepl">DeepL API</option>
            </select>
          </div>
          <div className="field">
            <label>Gemini API Key (선택)</label>
            <input className="input" type="password" placeholder="AIza..." value={draft.ai.gemini_api_key} onChange={(e) => setDraft({ ...draft, ai: { ...draft.ai, gemini_api_key: e.target.value } })} />
          </div>
          <div className="field">
            <label>Deepgram API Key (선택)</label>
            <input className="input" type="password" placeholder="dg_..." value={draft.ai.deepgram_api_key} onChange={(e) => setDraft({ ...draft, ai: { ...draft.ai, deepgram_api_key: e.target.value } })} />
          </div>
          <div className="field">
            <label>OpenAI API Key (선택)</label>
            <input className="input" type="password" placeholder="sk-..." value={draft.ai.openai_api_key} onChange={(e) => setDraft({ ...draft, ai: { ...draft.ai, openai_api_key: e.target.value } })} />
          </div>
          <div className="field">
            <label>DeepL API Key (선택)</label>
            <input className="input" type="password" placeholder="...:fx" value={draft.ai.deepl_api_key} onChange={(e) => setDraft({ ...draft, ai: { ...draft.ai, deepl_api_key: e.target.value } })} />
          </div>
        </div>
      </div>

      {/* 2. Audio Device & 8/8 (up to 64ch) Channel Mapper */}
      <div className="settings-card">
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 8 }}>
          <h3><Sliders size={16} color="#10b981" /> 오디오 장치 및 채널 매핑 (OP-MIC + 인터콤 {intercomCount}ch)</h3>
          <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
            {[
              { count: 16, label: '8×8 (16ch)' },
              { count: 24, label: '12×12 (24ch)' },
              { count: 32, label: '16×16 (32ch)' },
              { count: 64, label: '32×32 (64ch)' },
            ].map((p) => (
              <button
                key={p.count}
                className={`btn sm ${intercomCount === p.count ? 'active' : ''}`}
                onClick={() => handleExpand(p.count)}
              >
                {p.label}
              </button>
            ))}
          </div>
        </div>

        <div className="grid-2">
          <div className="field">
            <label>🎙️ 오퍼레이터 전용 마이크 장치 (OP-MIC · 8x8과 독립 동시 실행)</label>
            <select
              className="select"
              value={draft.audio.operator_mic_device_index ?? ''}
              onChange={(e) => {
                const val = e.target.value === '' ? null : Number(e.target.value);
                const found = devices.find((d) => d.index === val);
                setDraft({
                  ...draft,
                  audio: {
                    ...draft.audio,
                    operator_mic_device_index: val,
                    operator_mic_device_name: found ? found.name : 'Default System Mic',
                  },
                });
              }}
            >
              <option value="">{hostLabel} 기본 내장/시스템 마이크</option>
              {devices.map((d) => (
                <option key={d.index} value={d.index}>
                  [{d.index}] {d.name} ({d.max_input_channels}ch)
                </option>
              ))}
            </select>
          </div>

          <div className="field">
            <label>🎛️ 메인 인터콤 오디오 인터페이스 (USB 16~64ch / Dante DVS / AES67 · 48kHz 자동 리샘플링)</label>
            <select
              className="select"
              value={draft.audio.input_device_index ?? ''}
              onChange={(e) => {
                const val = e.target.value === '' ? null : Number(e.target.value);
                const found = devices.find((d) => d.index === val);
                setDraft({
                  ...draft,
                  audio: {
                    ...draft.audio,
                    input_device_index: val,
                    input_device_name: found ? found.name : 'Default System Input',
                  },
                });
              }}
            >
              <option value="">시스템 기본 입력 장치</option>
              {devices.map((d) => (
                <option key={d.index} value={d.index}>
                  [{d.index}] {d.name} ({d.max_input_channels}ch · {(d.default_samplerate / 1000).toFixed(1)}kHz)
                </option>
              ))}
            </select>
            {status?.audio.running && status.audio.device.native_samplerate && (
              <span style={{ fontSize: 11, color: '#6ee7b7', fontFamily: 'var(--mono)' }}>
                LIVE: {status.audio.device.native_samplerate}Hz → {status.audio.device.sample_rate || 16000}Hz 자동 변환 중
              </span>
            )}
          </div>
        </div>

        <div className="grid-2">
          <div className="field">
            <label>4-Wire / 인터콤 크로스토크 에코 중복 억제</label>
            <label style={{ display: 'flex', alignItems: 'center', gap: 8, paddingTop: 6, color: 'var(--text-0)', fontSize: 12 }}>
              <input
                type="checkbox"
                checked={draft.audio.echo_suppression_enabled}
                onChange={(e) => setDraft({ ...draft, audio: { ...draft.audio, echo_suppression_enabled: e.target.checked } })}
              />
              동시 유입 크로스토크 자동 억제 ({draft.audio.echo_window_ms}ms)
            </label>
          </div>
          <div className="field">
            <label>RAM Instant Replay (디스크 무저장 프라이버시)</label>
            <label style={{ display: 'flex', alignItems: 'center', gap: 8, paddingTop: 6, color: 'var(--text-0)', fontSize: 12 }}>
              <input
                type="checkbox"
                checked={draft.audio.ram_replay_enabled}
                onChange={(e) => setDraft({ ...draft, audio: { ...draft.audio, ram_replay_enabled: e.target.checked } })}
              />
              RAM {draft.audio.ram_replay_seconds}초 즉시 다시 듣기 활성
            </label>
          </div>
        </div>

        <div style={{ overflowX: 'auto' }}>
          <table className="data-table">
            <thead>
              <tr>
                <th>활성</th>
                <th>약칭</th>
                <th>채널 이름</th>
                <th>방향</th>
                <th>물리 Ch</th>
                <th>DSP 프리셋</th>
                <th>원어</th>
                <th>번역 대상 언어</th>
                <th>소속 그룹</th>
                <th>색상</th>
              </tr>
            </thead>
            <tbody>
              {draft.channels.map((ch, idx) => (
                <tr key={ch.id}>
                  <td>
                    <input
                      type="checkbox"
                      checked={ch.enabled}
                      onChange={(e) => {
                        const next = [...draft.channels];
                        next[idx] = { ...ch, enabled: e.target.checked };
                        setDraft({ ...draft, channels: next });
                      }}
                    />
                  </td>
                  <td>
                    <input
                      className="input"
                      style={{ width: 64 }}
                      value={ch.short_label}
                      onChange={(e) => {
                        const next = [...draft.channels];
                        next[idx] = { ...ch, short_label: e.target.value };
                        setDraft({ ...draft, channels: next });
                      }}
                    />
                  </td>
                  <td>
                    <input
                      className="input"
                      style={{ width: 170 }}
                      value={ch.name}
                      onChange={(e) => {
                        const next = [...draft.channels];
                        next[idx] = { ...ch, name: e.target.value };
                        setDraft({ ...draft, channels: next });
                      }}
                    />
                  </td>
                  <td>
                    <select
                      className="select"
                      value={ch.direction}
                      onChange={(e) => {
                        const next = [...draft.channels];
                        next[idx] = { ...ch, direction: e.target.value as Direction };
                        setDraft({ ...draft, channels: next });
                      }}
                    >
                      <option value="rx_clearcom">Remote / External RX</option>
                      <option value="tx_laon">House / Local TX</option>
                      <option value="internal">Internal</option>
                    </select>
                  </td>
                  <td>
                    {ch.id === 'ch_op_mic' ? (
                      <span className="pill kw">전용</span>
                    ) : (
                      <input
                        className="input"
                        type="number"
                        min={1}
                        max={32}
                        style={{ width: 58 }}
                        value={ch.physical_input ?? 1}
                        onChange={(e) => {
                          const next = [...draft.channels];
                          next[idx] = { ...ch, physical_input: Number(e.target.value) };
                          setDraft({ ...draft, channels: next });
                        }}
                      />
                    )}
                  </td>
                  <td>
                    <select
                      className="select"
                      value={ch.preset}
                      onChange={(e) => {
                        const next = [...draft.channels];
                        next[idx] = { ...ch, preset: e.target.value as InputPreset };
                        setDraft({ ...draft, channels: next });
                      }}
                    >
                      <option value="intercom">Intercom 4W</option>
                      <option value="speech_music">Speech+Music</option>
                      <option value="clean">Clean Mic</option>
                    </select>
                  </td>
                  <td>
                    <select
                      className="select"
                      value={ch.source_lang}
                      onChange={(e) => {
                        const next = [...draft.channels];
                        next[idx] = { ...ch, source_lang: e.target.value };
                        setDraft({ ...draft, channels: next });
                      }}
                    >
                      <option value="auto">Auto</option>
                      <option value="en">EN</option>
                      <option value="ko">KO</option>
                      <option value="ja">JA</option>
                      <option value="zh">ZH</option>
                      <option value="es">ES</option>
                    </select>
                  </td>
                  <td>
                    <div style={{ display: 'flex', gap: 3, flexWrap: 'wrap' }}>
                      {TARGET_LANG_OPTIONS.map((lg) => {
                        const on = ch.target_langs.includes(lg);
                        return (
                          <button
                            key={lg}
                            type="button"
                            className={`btn sm ${on ? 'active' : ''}`}
                            style={{ padding: '1px 5px', fontSize: 10 }}
                            onClick={() => {
                              const next = [...draft.channels];
                              next[idx] = { ...ch, target_langs: toggleListValue(ch.target_langs, lg) };
                              setDraft({ ...draft, channels: next });
                            }}
                          >
                            {lg.toUpperCase()}
                          </button>
                        );
                      })}
                    </div>
                  </td>
                  <td>
                    <div style={{ display: 'flex', gap: 3, flexWrap: 'wrap', maxWidth: 180 }}>
                      {draft.groups.map((grp) => {
                        const on = ch.group_ids.includes(grp.id);
                        return (
                          <button
                            key={grp.id}
                            type="button"
                            className={`btn sm ${on ? 'active' : ''}`}
                            style={{ padding: '1px 5px', fontSize: 10, borderColor: on ? grp.color : undefined }}
                            onClick={() => {
                              const next = [...draft.channels];
                              next[idx] = { ...ch, group_ids: toggleListValue(ch.group_ids, grp.id) };
                              setDraft({ ...draft, channels: next });
                            }}
                          >
                            {grp.name.slice(0, 8)}
                          </button>
                        );
                      })}
                    </div>
                  </td>
                  <td>
                    <input
                      type="color"
                      value={ch.color}
                      onChange={(e) => {
                        const next = [...draft.channels];
                        next[idx] = { ...ch, color: e.target.value };
                        setDraft({ ...draft, channels: next });
                      }}
                    />
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>

      {/* 2.5 Channel Groups Manager */}
      <div className="settings-card">
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
          <h3><Layers size={16} color="#6366f1" /> 채널 그룹 관리 (Groups)</h3>
          <button className="btn sm" onClick={addGroup}><Plus size={12} /> 그룹 추가</button>
        </div>
        <table className="data-table">
          <thead>
            <tr>
              <th>그룹 이름</th>
              <th>설명</th>
              <th>색상</th>
              <th></th>
            </tr>
          </thead>
          <tbody>
            {draft.groups.map((g, i) => (
              <tr key={g.id}>
                <td><input className="input" style={{ width: '100%' }} value={g.name} onChange={(e) => { const n = [...draft.groups]; n[i] = { ...g, name: e.target.value }; setDraft({ ...draft, groups: n }); }} /></td>
                <td><input className="input" style={{ width: '100%' }} value={g.description} onChange={(e) => { const n = [...draft.groups]; n[i] = { ...g, description: e.target.value }; setDraft({ ...draft, groups: n }); }} /></td>
                <td><input type="color" value={g.color} onChange={(e) => { const n = [...draft.groups]; n[i] = { ...g, color: e.target.value }; setDraft({ ...draft, groups: n }); }} /></td>
                <td><button className="btn sm" onClick={() => deleteGroup(g.id)}><Trash2 size={12} /></button></td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      {/* 3. Show-Term Dictionary */}
      <div className="settings-card">
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
          <h3><BookOpen size={16} color="#f59e0b" /> 방송 전문 용어 교정 사전 (Show-Term Glossary & Emoji)</h3>
          <button className="btn sm" onClick={addGlossary}><Plus size={12} /> 용어 추가</button>
        </div>
        <table className="data-table">
          <thead>
            <tr>
              <th>오인식 단어 / 패턴</th>
              <th>교정 용어</th>
              <th>이모지</th>
              <th>STT 부스팅</th>
              <th></th>
            </tr>
          </thead>
          <tbody>
            {draft.glossary.map((g, i) => (
              <tr key={g.id}>
                <td><input className="input" style={{ width: '100%' }} value={g.wrong} onChange={(e) => { const n = [...draft.glossary]; n[i] = { ...g, wrong: e.target.value }; setDraft({ ...draft, glossary: n }); }} /></td>
                <td><input className="input" style={{ width: '100%' }} value={g.correct} onChange={(e) => { const n = [...draft.glossary]; n[i] = { ...g, correct: e.target.value }; setDraft({ ...draft, glossary: n }); }} /></td>
                <td><input className="input" style={{ width: 64 }} value={g.emoji} onChange={(e) => { const n = [...draft.glossary]; n[i] = { ...g, emoji: e.target.value }; setDraft({ ...draft, glossary: n }); }} /></td>
                <td><input type="checkbox" checked={g.boost_stt} onChange={(e) => { const n = [...draft.glossary]; n[i] = { ...g, boost_stt: e.target.checked }; setDraft({ ...draft, glossary: n }); }} /></td>
                <td><button className="btn sm" onClick={() => setDraft({ ...draft, glossary: draft.glossary.filter((_, x) => x !== i) })}><Trash2 size={12} /></button></td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      {/* 4. ProdCom Automation Rules + OSC & MIDI */}
      <div className="settings-card">
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
          <h3><Zap size={16} color="#a855f7" /> 키워드 큐 자동화 규칙 (Standby / GO / HOLD / CALL / OSC)</h3>
          <button className="btn sm" onClick={addRule}><Plus size={12} /> 규칙 추가</button>
        </div>
        <div style={{ overflowX: 'auto' }}>
        <table className="data-table">
          <thead>
            <tr>
              <th>활성</th>
              <th>규칙 이름</th>
              <th>키워드 / Regex</th>
              <th>Regex</th>
              <th>이모지</th>
              <th>HUD 큐 상태</th>
              <th>CALL</th>
              <th>적용 그룹 (비우면 전체)</th>
              <th>연결 OSC / MIDI 타겟</th>
              <th></th>
            </tr>
          </thead>
          <tbody>
            {draft.rules.map((r, i) => (
              <tr key={r.id}>
                <td><input type="checkbox" checked={r.enabled} onChange={(e) => { const n = [...draft.rules]; n[i] = { ...r, enabled: e.target.checked }; setDraft({ ...draft, rules: n }); }} /></td>
                <td><input className="input" style={{ width: 130 }} value={r.name} onChange={(e) => { const n = [...draft.rules]; n[i] = { ...r, name: e.target.value }; setDraft({ ...draft, rules: n }); }} /></td>
                <td><input className="input" style={{ width: 185 }} value={r.pattern} onChange={(e) => { const n = [...draft.rules]; n[i] = { ...r, pattern: e.target.value }; setDraft({ ...draft, rules: n }); }} /></td>
                <td><input type="checkbox" checked={r.is_regex} onChange={(e) => { const n = [...draft.rules]; n[i] = { ...r, is_regex: e.target.checked }; setDraft({ ...draft, rules: n }); }} /></td>
                <td><input className="input" style={{ width: 46 }} value={r.emoji} onChange={(e) => { const n = [...draft.rules]; n[i] = { ...r, emoji: e.target.value }; setDraft({ ...draft, rules: n }); }} /></td>
                <td>
                  <select className="select" value={r.cue_state || ''} onChange={(e) => { const n = [...draft.rules]; n[i] = { ...r, cue_state: (e.target.value || null) as AutomationRule['cue_state'] }; setDraft({ ...draft, rules: n }); }}>
                    <option value="">없음</option>
                    <option value="STANDBY">STANDBY</option>
                    <option value="READY">READY</option>
                    <option value="GO">GO</option>
                    <option value="HOLD">HOLD</option>
                    <option value="CLEAR">CLEAR</option>
                  </select>
                </td>
                <td><input type="checkbox" checked={r.trigger_call} onChange={(e) => { const n = [...draft.rules]; n[i] = { ...r, trigger_call: e.target.checked }; setDraft({ ...draft, rules: n }); }} /></td>
                <td>
                  <div style={{ display: 'flex', gap: 3, flexWrap: 'wrap', maxWidth: 160 }}>
                    {draft.groups.map((grp) => {
                      const on = r.group_ids.includes(grp.id);
                      return (
                        <button
                          key={grp.id}
                          type="button"
                          className={`btn sm ${on ? 'active' : ''}`}
                          style={{ padding: '1px 5px', fontSize: 10 }}
                          onClick={() => {
                            const n = [...draft.rules];
                            n[i] = { ...r, group_ids: toggleListValue(r.group_ids, grp.id) };
                            setDraft({ ...draft, rules: n });
                          }}
                        >
                          {grp.name.slice(0, 8)}
                        </button>
                      );
                    })}
                  </div>
                </td>
                <td>
                  <div style={{ display: 'flex', gap: 3, flexWrap: 'wrap', maxWidth: 210 }}>
                    {draft.osc_targets.map((osc) => {
                      const on = r.osc_target_ids.includes(osc.id);
                      return (
                        <button
                          key={osc.id}
                          type="button"
                          className={`btn sm ${on ? 'active' : ''}`}
                          style={{ padding: '1px 5px', fontSize: 10 }}
                          onClick={() => {
                            const n = [...draft.rules];
                            n[i] = { ...r, osc_target_ids: toggleListValue(r.osc_target_ids, osc.id) };
                            setDraft({ ...draft, rules: n });
                          }}
                        >
                          OSC:{osc.name.slice(0, 10)}
                        </button>
                      );
                    })}
                    {draft.midi_targets.map((mid) => {
                      const on = r.midi_target_ids.includes(mid.id);
                      return (
                        <button
                          key={mid.id}
                          type="button"
                          className={`btn sm ${on ? 'active' : ''}`}
                          style={{ padding: '1px 5px', fontSize: 10 }}
                          onClick={() => {
                            const n = [...draft.rules];
                            n[i] = { ...r, midi_target_ids: toggleListValue(r.midi_target_ids, mid.id) };
                            setDraft({ ...draft, rules: n });
                          }}
                        >
                          MIDI:{mid.name.slice(0, 8)}
                        </button>
                      );
                    })}
                  </div>
                </td>
                <td><button className="btn sm" onClick={() => setDraft({ ...draft, rules: draft.rules.filter((_, x) => x !== i) })}><Trash2 size={12} /></button></td>
              </tr>
            ))}
          </tbody>
        </table>
        </div>
      </div>

      {/* 5. OSC & MIDI Hardware Targets */}
      <div className="settings-card">
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 8 }}>
          <h3>
            <Radio size={16} color="#ec4899" />{' '}
            {isMac ? '양방향 OSC (DiGiCo / QLab / Companion) & CoreMIDI' : '양방향 OSC (DiGiCo / QLab / Companion) & Windows MIDI'}
          </h3>
          <div style={{ display: 'flex', gap: 6 }}>
            <button className="btn sm" onClick={addOSC}><Plus size={12} /> OSC 타겟 추가</button>
            <button className="btn sm" onClick={addMIDI}><Plus size={12} /> MIDI 타겟 추가</button>
          </div>
        </div>
        <div style={{ fontSize: 12, color: 'var(--text-2)', fontFamily: 'var(--mono)' }}>
          Inbound OSC UDP: {status?.osc.inbound_running ? `LISTENING :${status.osc.inbound_port}` : 'OFF'} · Companion HTTP API: <code>POST /api/companion/call</code>, <code>POST /api/companion/marker</code>
        </div>
        <div style={{ overflowX: 'auto' }}>
        <table className="data-table">
          <thead>
            <tr>
              <th>활성</th>
              <th>OSC 이름</th>
              <th>Host IP</th>
              <th>Port</th>
              <th>OSC Address</th>
              <th>테스트</th>
              <th></th>
            </tr>
          </thead>
          <tbody>
            {draft.osc_targets.map((t, i) => (
              <tr key={t.id}>
                <td><input type="checkbox" checked={t.enabled} onChange={(e) => { const n = [...draft.osc_targets]; n[i] = { ...t, enabled: e.target.checked }; setDraft({ ...draft, osc_targets: n }); }} /></td>
                <td><input className="input" value={t.name} onChange={(e) => { const n = [...draft.osc_targets]; n[i] = { ...t, name: e.target.value }; setDraft({ ...draft, osc_targets: n }); }} /></td>
                <td><input className="input" style={{ width: 120 }} value={t.host} onChange={(e) => { const n = [...draft.osc_targets]; n[i] = { ...t, host: e.target.value }; setDraft({ ...draft, osc_targets: n }); }} /></td>
                <td><input className="input" type="number" style={{ width: 76 }} value={t.port} onChange={(e) => { const n = [...draft.osc_targets]; n[i] = { ...t, port: Number(e.target.value) }; setDraft({ ...draft, osc_targets: n }); }} /></td>
                <td><input className="input" style={{ width: 180 }} value={t.address} onChange={(e) => { const n = [...draft.osc_targets]; n[i] = { ...t, address: e.target.value }; setDraft({ ...draft, osc_targets: n }); }} /></td>
                <td><button className="btn sm" onClick={() => testOSC(t)}>Test Fire</button></td>
                <td>
                  <button
                    className="btn sm"
                    onClick={() =>
                      setDraft({
                        ...draft,
                        osc_targets: draft.osc_targets.filter((_, x) => x !== i),
                        rules: draft.rules.map((r) => ({ ...r, osc_target_ids: r.osc_target_ids.filter((id) => id !== t.id) })),
                      })
                    }
                  >
                    <Trash2 size={12} />
                  </button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
        </div>

        <div style={{ marginTop: 10, fontSize: 12, color: 'var(--text-2)' }}>
          감지된 {isMac ? 'CoreMIDI' : 'MIDI'} 출력 포트:{' '}
          {status?.midi_ports.outputs.length
            ? status.midi_ports.outputs.join(', ')
            : isMac
              ? '없음 (macOS Audio MIDI Setup에서 IAC Driver 활성화 가능)'
              : '없음 (loopMIDI 가상 포트 또는 USB MIDI 장치 연결 가능)'}
        </div>
        <div style={{ overflowX: 'auto' }}>
        <table className="data-table">
          <thead>
            <tr>
              <th>활성</th>
              <th>MIDI 이름</th>
              <th>출력 포트</th>
              <th>타입</th>
              <th>Ch</th>
              <th>Note/CC</th>
              <th>Val</th>
              <th>테스트</th>
              <th></th>
            </tr>
          </thead>
          <tbody>
            {draft.midi_targets.map((m, i) => (
              <tr key={m.id}>
                <td><input type="checkbox" checked={m.enabled} onChange={(e) => { const n = [...draft.midi_targets]; n[i] = { ...m, enabled: e.target.checked }; setDraft({ ...draft, midi_targets: n }); }} /></td>
                <td><input className="input" style={{ width: 140 }} value={m.name} onChange={(e) => { const n = [...draft.midi_targets]; n[i] = { ...m, name: e.target.value }; setDraft({ ...draft, midi_targets: n }); }} /></td>
                <td>
                  <select className="select" value={m.port_name} onChange={(e) => { const n = [...draft.midi_targets]; n[i] = { ...m, port_name: e.target.value }; setDraft({ ...draft, midi_targets: n }); }}>
                    <option value="">기본 포트</option>
                    {(status?.midi_ports.outputs || []).map((p) => (
                      <option key={p} value={p}>{p}</option>
                    ))}
                  </select>
                </td>
                <td>
                  <select className="select" value={m.msg_type} onChange={(e) => { const n = [...draft.midi_targets]; n[i] = { ...m, msg_type: e.target.value as MIDITarget['msg_type'] }; setDraft({ ...draft, midi_targets: n }); }}>
                    <option value="note_on">Note On</option>
                    <option value="control_change">CC</option>
                    <option value="program_change">PC</option>
                  </select>
                </td>
                <td><input className="input" type="number" min={0} max={15} style={{ width: 52 }} value={m.channel} onChange={(e) => { const n = [...draft.midi_targets]; n[i] = { ...m, channel: Number(e.target.value) }; setDraft({ ...draft, midi_targets: n }); }} /></td>
                <td><input className="input" type="number" min={0} max={127} style={{ width: 58 }} value={m.note_or_cc} onChange={(e) => { const n = [...draft.midi_targets]; n[i] = { ...m, note_or_cc: Number(e.target.value) }; setDraft({ ...draft, midi_targets: n }); }} /></td>
                <td><input className="input" type="number" min={0} max={127} style={{ width: 58 }} value={m.value} onChange={(e) => { const n = [...draft.midi_targets]; n[i] = { ...m, value: Number(e.target.value) }; setDraft({ ...draft, midi_targets: n }); }} /></td>
                <td><button className="btn sm" onClick={() => testMIDI(m)}>Test Fire</button></td>
                <td>
                  <button
                    className="btn sm"
                    onClick={() =>
                      setDraft({
                        ...draft,
                        midi_targets: draft.midi_targets.filter((_, x) => x !== i),
                        rules: draft.rules.map((r) => ({ ...r, midi_target_ids: r.midi_target_ids.filter((id) => id !== m.id) })),
                      })
                    }
                  >
                    <Trash2 size={12} />
                  </button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
        </div>
      </div>

      {/* 6. Multiviewer Overlay & Operator Security */}
      <div className="settings-card">
        <h3><HardDrive size={16} color="#38bdf8" /> 외부/뷰어 입장 보안 (Room PIN) & OBS 투명 오버레이</h3>
        <div className="grid-3">
          <div className="field">
            <label>뷰어 입장 코드 (Room PIN · 기본 0000 / 비워두면 PIN 해제)</label>
            <input
              className="input"
              type="text"
              placeholder="예: 0000 또는 4~8자리 숫자"
              value={draft.control.viewer_pin ?? ''}
              onChange={(e) =>
                setDraft({
                  ...draft,
                  control: { ...draft.control, viewer_pin: e.target.value },
                })
              }
            />
          </div>
          <div className="field">
            <label>원격 오퍼레이터 잠금 해제 비밀번호 (기본 1234)</label>
            <input
              className="input"
              type="password"
              placeholder="기본값: 1234"
              value={draft.control.operator_password ?? ''}
              onChange={(e) =>
                setDraft({
                  ...draft,
                  control: { ...draft.control, operator_password: e.target.value },
                })
              }
            />
          </div>
          <div className="field">
            <label>OBS / 멀티뷰어 투명 오버레이 URL</label>
            <div style={{ fontFamily: 'var(--mono)', fontSize: 11, background: 'var(--bg-0)', padding: '8px 10px', borderRadius: 6, color: '#7dd3fc', overflowX: 'auto' }}>
              {(status?.lan_url || window.location.origin) +
                `/overlay?lang=ko&mode=trans_first&lines=4&font=26${draft.control.viewer_pin ? `&pin=${encodeURIComponent(draft.control.viewer_pin)}` : ''}`}
            </div>
          </div>
        </div>
      </div>
    </div>
  );
};
