import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  AlertTriangle,
  ArrowLeftRight,
  Columns3,
  Copy,
  Download,
  ExternalLink,
  Flag,
  Globe,
  Layers,
  List,
  Lock,
  MessageSquare,
  Mic,
  MicOff,
  Play,
  Radio,
  Send,
  Settings,
  ShieldCheck,
  Square,
  Trash2,
  Unlock,
  Users,
  Volume2,
  VolumeX,
  Wifi,
  WifiOff,
  X,
} from 'lucide-react';
import {
  ActionLogEntry,
  AppConfig,
  ChannelConfig,
  CueStatus,
  DirectMessage,
  DisplayMode,
  MeterInfo,
  SystemStatus,
  TimelineEvent,
  ViewerInfo,
  ViewTab,
} from './types';
import { CallModal } from './components/CallModal';
import { OverlayView } from './views/OverlayView';
import { ConversationView, ConvItem } from './views/ConversationView';
import { DirectMessageView } from './views/DirectMessageView';
import { SettingsView } from './views/SettingsView';

function dbToPercent(db: number): number {
  if (db <= -60) return 0;
  return Math.max(0, Math.min(100, ((db + 60) / 60) * 100));
}

function liveTimecode(): string {
  const d = new Date();
  const hh = String(d.getHours()).padStart(2, '0');
  const mm = String(d.getMinutes()).padStart(2, '0');
  const ss = String(d.getSeconds()).padStart(2, '0');
  const ff = String(Math.floor((d.getMilliseconds() / 1000) * 30)).padStart(2, '0');
  return `${hh}:${mm}:${ss}:${ff}`;
}

export const App: React.FC = () => {
  const isOverlayRoute = window.location.pathname.startsWith('/overlay');

  const [connected, setConnected] = useState(false);
  const [config, setConfig] = useState<AppConfig | null>(null);
  const [status, setStatus] = useState<SystemStatus | null>(null);
  const [events, setEvents] = useState<TimelineEvent[]>([]);
  const [actionLog, setActionLog] = useState<ActionLogEntry[]>([]);
  const [meters, setMeters] = useState<Record<string, MeterInfo>>({});
  const [overlapActive, setOverlapActive] = useState(false);
  const [viewers, setViewers] = useState<ViewerInfo[]>([]);
  const [cue, setCue] = useState<CueStatus>({ state: null, label: '', channel: '', updated_ms: 0 });
  const [activeCall, setActiveCall] = useState<TimelineEvent | null>(null);

  // Host vs Remote LAN/Cloudflare Viewer role & Room PIN separation
  const isLocalHostname = ['127.0.0.1', 'localhost', '::1'].includes(window.location.hostname);
  const [isLocalHost, setIsLocalHost] = useState<boolean>(isLocalHostname);
  const [operatorToken, setOperatorToken] = useState<string>(() => sessionStorage.getItem('ihub_op_token') || '');
  const [viewerToken, setViewerToken] = useState<string>(() => sessionStorage.getItem('ihub_pin_token') || '');
  const [pinGateOpen, setPinGateOpen] = useState<boolean>(false);
  const [pinInput, setPinInput] = useState<string>('');
  const [pinError, setPinError] = useState<string>('');
  const [wsReconnectNonce, setWsReconnectNonce] = useState<number>(0);
  const [isOperatorMode, setIsOperatorMode] = useState<boolean>(() => isLocalHostname || Boolean(sessionStorage.getItem('ihub_op_token')));
  const [showJoinModal, setShowJoinModal] = useState<boolean>(() => !isOverlayRoute && !isLocalHostname && !localStorage.getItem('ihub_name_confirmed'));
  const [joinNameInput, setJoinNameInput] = useState<string>(() => localStorage.getItem('ihub_name') || '');
  const [unlockModalOpen, setUnlockModalOpen] = useState<boolean>(false);
  const [unlockPassword, setUnlockPassword] = useState<string>('');
  const [unlockError, setUnlockError] = useState<string>('');

  // Viewer preferences (independent per Mac/Windows browser!)
  const [tab, setTab] = useState<ViewTab>('timeline');
  const [viewerName, setViewerName] = useState<string>(() => {
    const saved = localStorage.getItem('ihub_name');
    if (saved) return saved;
    const ua = navigator.userAgent || '';
    if (isLocalHostname) return ua.includes('Windows') ? 'Win-Operator' : 'Mac-Operator';
    const prefix = ua.includes('Windows') ? 'Win' : ua.includes('iPad') ? 'iPad' : ua.includes('iPhone') ? 'iPhone' : 'Crew';
    const rand = Math.floor(10 + Math.random() * 89);
    return `${prefix}-${rand}`;
  });
  const [viewerLang, setViewerLang] = useState<string>(() => localStorage.getItem('ihub_lang') || 'ko');
  const [displayMode, setDisplayMode] = useState<DisplayMode>('trans_first');
  const [fontSize, setFontSize] = useState<number>(17);
  const [selectedChannels, setSelectedChannels] = useState<Set<string>>(new Set()); // Empty = all
  const [selectedGroup, setSelectedGroup] = useState<string>('');
  const [autoScroll, setAutoScroll] = useState(true);
  const [clock, setClock] = useState(liveTimecode());
  const [copiedLan, setCopiedLan] = useState(false);
  const [copiedExt, setCopiedExt] = useState(false);
  const [aiReadyBanner, setAiReadyBanner] = useState(false);
  const prevAiLoadingRef = useRef(false);

  // Inputs
  const [hybridChannelId, setHybridChannelId] = useState<string>('');
  const [hybridText, setHybridText] = useState('');
  const [chatText, setChatText] = useState('');
  const [callDialogOpen, setCallDialogOpen] = useState(false);
  const [callMessage, setCallMessage] = useState('ATTENTION — CHECK INTERCOM');
  const [callTarget, setCallTarget] = useState('ALL');
  const [playingClip, setPlayingClip] = useState<string | null>(null);
  const [mobileDrawer, setMobileDrawer] = useState<'channels' | 'chat' | null>(null);
  const [hideDisabledChannels, setHideDisabledChannels] = useState<boolean>(true);
  const [toastError, setToastError] = useState<string>('');
  const [dmMessages, setDmMessages] = useState<DirectMessage[]>([]);
  const [unreadDmCount, setUnreadDmCount] = useState<number>(0);
  const [convItems, setConvItems] = useState<ConvItem[]>([]);

  const wsRef = useRef<WebSocket | null>(null);
  const tabRef = useRef<ViewTab>(tab);
  const viewerNameRef = useRef<string>(viewerName);
  const operatorTokenRef = useRef<string>(operatorToken);
  const viewerTokenRef = useRef<string>(viewerToken);
  const timelineEndRef = useRef<HTMLDivElement | null>(null);
  const audioPlayerRef = useRef<HTMLAudioElement | null>(null);

  // Timecode ticker
  useEffect(() => {
    const id = setInterval(() => setClock(liveTimecode()), 100);
    return () => clearInterval(id);
  }, []);

  useEffect(() => {
    tabRef.current = tab;
    if (tab === 'dm') setUnreadDmCount(0);
  }, [tab]);

  // Persist viewer prefs & sync refs (fixes Stale Closure on targeted CALL + WS reconnect)
  useEffect(() => {
    viewerNameRef.current = viewerName;
    operatorTokenRef.current = operatorToken;
    viewerTokenRef.current = viewerToken;
    localStorage.setItem('ihub_name', viewerName);
    localStorage.setItem('ihub_lang', viewerLang);
    if (wsRef.current && wsRef.current.readyState === WebSocket.OPEN) {
      wsRef.current.send(
        JSON.stringify({
          type: 'profile',
          name: viewerName,
          role: isOverlayRoute ? 'Overlay' : isOperatorMode ? 'Operator' : 'Viewer',
          token: operatorToken,
        })
      );
    }
  }, [viewerName, viewerLang, isOverlayRoute, isOperatorMode, operatorToken, viewerToken]);

  // WebSocket connection with auto-reconnect + Room PIN Gate
  useEffect(() => {
    let closed = false;
    let timer: number | undefined;

    const connect = () => {
      const proto = window.location.protocol === 'https:' ? 'wss' : 'ws';
      const curName = viewerNameRef.current;
      const curTok = operatorTokenRef.current;
      const curPinTok = viewerTokenRef.current;
      const urlPin = new URLSearchParams(window.location.search).get('pin') || '';
      const initialRole = isOverlayRoute ? 'Overlay' : (isLocalHostname || Boolean(curTok)) ? 'Operator' : 'Viewer';
      const url = `${proto}://${window.location.host}/ws?name=${encodeURIComponent(curName)}&role=${initialRole}&mode=${isOverlayRoute ? 'overlay' : 'dashboard'}&token=${encodeURIComponent(curTok)}&pin_token=${encodeURIComponent(curPinTok)}${urlPin ? `&pin=${encodeURIComponent(urlPin)}` : ''}`;
      const ws = new WebSocket(url);
      wsRef.current = ws;

      ws.onopen = () => setConnected(true);
      ws.onclose = (ev) => {
        setConnected(false);
        if (!closed && ev.code !== 4401) {
          timer = window.setTimeout(connect, 1800);
        }
      };
      ws.onerror = () => ws.close();
      ws.onmessage = (ev) => {
        try {
          const msg = JSON.parse(ev.data);
          if (msg.type === 'auth_required') {
            setPinGateOpen(true);
            setViewerToken('');
            sessionStorage.removeItem('ihub_pin_token');
            return;
          }
          if (msg.type === 'init') {
            setPinGateOpen(false);
            const localHost = Boolean(msg.data.is_local_host);
            const verifiedOp = Boolean(msg.data.is_operator_verified);
            setIsLocalHost(localHost);
            setIsOperatorMode(localHost || verifiedOp);
            if (!localHost && !verifiedOp && operatorTokenRef.current) {
              // Token expired (e.g. server restarted) -> safely clear stale token
              setOperatorToken('');
              sessionStorage.removeItem('ihub_op_token');
            }
            if (!localHost && !localStorage.getItem('ihub_name_confirmed') && msg.data.client_ip) {
              const octet = String(msg.data.client_ip).split('.').pop() || '';
              if (octet && !joinNameInput) {
                const ua = navigator.userAgent || '';
                const prefix = ua.includes('Windows') ? 'Win' : ua.includes('iPad') ? 'iPad' : ua.includes('iPhone') ? 'iPhone' : 'Crew';
                const autoName = `${prefix}-${octet}`;
                setViewerName(autoName);
                setJoinNameInput(autoName);
              }
            }
            setConfig(msg.data.config);
            setStatus(msg.data.status);
            if (localHost && msg.data.status?.host_os === 'windows' && viewerNameRef.current === 'Mac-Operator') {
              setViewerName('Win-Operator');
            }
            setEvents(msg.data.events || []);
            setActionLog(msg.data.action_log || []);
            setViewers(msg.data.status?.viewers || []);
            if (msg.data.status?.cue) setCue(msg.data.status.cue);
          } else if (msg.type === 'event') {
            const incoming: TimelineEvent = msg.data;
            setEvents((prev) => {
              const idx = prev.findIndex((e) => e.id === incoming.id);
              if (idx >= 0) {
                const copy = [...prev];
                copy[idx] = incoming;
                return copy;
              }
              return [...prev.slice(-499), incoming];
            });
          } else if (msg.type === 'meters') {
            setMeters(msg.data.meters || {});
            setOverlapActive(Boolean(msg.data.overlap));
          } else if (msg.type === 'status') {
            setStatus(msg.data);
            if (msg.data?.viewers) setViewers(msg.data.viewers);
            if (msg.data?.cue) setCue(msg.data.cue);
            const audioSt = msg.data?.audio;
            if (audioSt && (!audioSt.running || !audioSt.operator_mic_running)) {
              setMeters((prev) => {
                const next = { ...prev };
                const silent = { db: -96, rms: 0, speaking: false, suppressed: false };
                if (!audioSt.operator_mic_running && next['ch_op_mic']) {
                  next['ch_op_mic'] = silent;
                }
                if (!audioSt.running) {
                  for (const k of Object.keys(next)) {
                    if (k !== 'ch_op_mic') next[k] = silent;
                  }
                }
                return next;
              });
              if (!audioSt.running) setOverlapActive(false);
            }
          } else if (msg.type === 'config_updated') {
            setConfig(msg.data);
          } else if (msg.type === 'viewers') {
            setViewers(msg.data || []);
          } else if (msg.type === 'cue_update') {
            setCue(msg.data);
          } else if (msg.type === 'call') {
            const callEvt: TimelineEvent = msg.data;
            const liveName = viewerNameRef.current;
            if (!isOverlayRoute && (callEvt.call_target === 'ALL' || callEvt.call_target === liveName)) {
              setActiveCall(callEvt);
            }
          } else if (msg.type === 'call_ack') {
            const updated: TimelineEvent = msg.data;
            setActiveCall((cur) => (cur && cur.id === updated.id ? updated : cur));
            setEvents((prev) => prev.map((e) => (e.id === updated.id ? updated : e)));
          } else if (msg.type === 'action_log') {
            setActionLog((prev) => [...prev.slice(-99), msg.data]);
          } else if (msg.type === 'dm') {
            const incomingDm: DirectMessage = msg.data;
            setDmMessages((prev) => (prev.some((m) => m.id === incomingDm.id) ? prev : [...prev.slice(-199), incomingDm]));
            if (incomingDm.sender !== viewerNameRef.current && tabRef.current !== 'dm') {
              setUnreadDmCount((c) => c + 1);
            }
          } else if (msg.type === 'session_cleared') {
            setEvents([]);
            setActionLog([]);
            setActiveCall(null);
          }
        } catch {
          // ignore parse error
        }
      };
    };

    connect();
    return () => {
      closed = true;
      if (timer) clearTimeout(timer);
      wsRef.current?.close();
    };
  }, [isOverlayRoute, wsReconnectNonce]); // eslint-disable-line react-hooks/exhaustive-deps

  // Auto-scroll timeline
  useEffect(() => {
    if (autoScroll && tab === 'timeline') {
      timelineEndRef.current?.scrollIntoView({ behavior: 'smooth' });
    }
  }, [events, autoScroll, tab]);

  const authHeaders = useCallback((json = false): Record<string, string> => {
    const h: Record<string, string> = {};
    if (json) h['Content-Type'] = 'application/json';
    if (operatorToken) h['X-Operator-Token'] = operatorToken;
    if (viewerToken) h['X-Viewer-Token'] = viewerToken;
    return h;
  }, [operatorToken, viewerToken]);

  const refreshStatus = useCallback(async () => {
    const r = await fetch('/api/status', { headers: authHeaders() });
    if (!r.ok) return;
    const d = await r.json();
    setStatus(d);
  }, [authHeaders]);

  const saveConfig = async (cfg: AppConfig) => {
    const r = await fetch('/api/config', {
      method: 'PUT',
      headers: authHeaders(true),
      body: JSON.stringify(cfg),
    });
    if (!r.ok) {
      const err = await r.json().catch(() => ({}));
      throw new Error(err.detail || '설정 저장 권한이 없습니다.');
    }
    const d = await r.json();
    setConfig(d);
  };

  useEffect(() => {
    const loadingNow =
      status?.ai.local_stt.status === 'loading' || status?.ai.local_translator.status === 'loading';
    if (loadingNow) {
      prevAiLoadingRef.current = true;
    } else if (prevAiLoadingRef.current) {
      prevAiLoadingRef.current = false;
      if (status?.ai.local_stt.status === 'ready' || status?.ai.local_translator.status === 'ready') {
        setAiReadyBanner(true);
        const t = setTimeout(() => setAiReadyBanner(false), 6000);
        return () => clearTimeout(t);
      }
    }
    return undefined;
  }, [status?.ai.local_stt.status, status?.ai.local_translator.status]);

  const showToastError = (msg: string) => {
    setToastError(msg);
    setTimeout(() => setToastError(''), 4500);
  };

  const toggleAudio = async () => {
    const endpoint = status?.audio.running ? '/api/audio/stop' : '/api/audio/start';
    const r = await fetch(endpoint, { method: 'POST', headers: authHeaders() });
    const d = await r.json().catch(() => ({}));
    if (!r.ok) {
      showToastError(d.detail || '인터콤 오디오 제어 권한이 없습니다.');
    } else if (d.error) {
      showToastError(`인터콤 오디오 오류: ${d.error}`);
    }
    await refreshStatus();
  };

  const toggleOperatorMic = async () => {
    const endpoint = status?.audio.operator_mic_running ? '/api/audio/operator-mic/stop' : '/api/audio/operator-mic/start';
    const r = await fetch(endpoint, { method: 'POST', headers: authHeaders() });
    const d = await r.json().catch(() => ({}));
    if (!r.ok) {
      showToastError(d.detail || 'OP 마이크 제어 권한이 없습니다.');
    } else if (d.operator_mic_error) {
      showToastError(`OP 마이크 오류: ${d.operator_mic_error}`);
    }
    await refreshStatus();
  };

  const toggleSimulator = async () => {
    if (status?.simulator_running) {
      await fetch('/api/simulator/stop', { method: 'POST', headers: authHeaders() });
    } else {
      await fetch('/api/simulator/start', { method: 'POST', headers: authHeaders() });
    }
    await refreshStatus();
  };

  const toggleTunnel = async () => {
    const active = status?.tunnel?.state === 'running' || status?.tunnel?.state === 'starting';
    const endpoint = active ? '/api/tunnel/stop' : '/api/tunnel/start';
    const r = await fetch(endpoint, { method: 'POST', headers: authHeaders() });
    const d = await r.json().catch(() => ({}));
    if (!r.ok) {
      showToastError(d.detail || '외부 링크 제어 권한이 없습니다.');
    } else if (d.error) {
      showToastError(`외부 링크 오류: ${d.error}`);
    }
    await refreshStatus();
  };

  const toggleMute = async (chId: string) => {
    await fetch(`/api/channels/${chId}/toggle-mute`, { method: 'POST', headers: authHeaders() });
  };

  const toggleChannelFilter = (chId: string) => {
    setSelectedChannels((prev) => {
      const next = new Set(prev);
      if (next.has(chId)) next.delete(chId);
      else next.add(chId);
      return next;
    });
  };

  const playReplay = (clipId: string) => {
    if (audioPlayerRef.current) {
      audioPlayerRef.current.pause();
    }
    const qs = viewerToken ? `?pin_token=${encodeURIComponent(viewerToken)}` : '';
    const audio = new Audio(`/api/replay/${clipId}${qs}`);
    audioPlayerRef.current = audio;
    setPlayingClip(clipId);
    audio.onended = () => setPlayingClip(null);
    audio.onerror = () => setPlayingClip(null);
    audio.play().catch(() => setPlayingClip(null));
  };

  const sendHybridText = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!hybridText.trim()) return;
    await fetch('/api/chat', {
      method: 'POST',
      headers: authHeaders(true),
      body: JSON.stringify({
        sender: viewerName,
        text: hybridText.trim(),
        channel_id: hybridChannelId || null,
      }),
    });
    setHybridText('');
  };

  const sendCrewChat = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!chatText.trim()) return;
    await fetch('/api/chat', {
      method: 'POST',
      headers: authHeaders(true),
      body: JSON.stringify({ sender: viewerName, text: chatText.trim(), channel_id: null }),
    });
    setChatText('');
  };

  const sendDM = async (recipient: string, text: string, targetLang: string) => {
    await fetch('/api/dm', {
      method: 'POST',
      headers: authHeaders(true),
      body: JSON.stringify({
        sender: viewerName,
        recipient,
        text,
        target_lang: targetLang,
      }),
    });
  };

  const startDmIsol = async (recipient: string, targetLang: string) => {
    const r = await fetch('/api/dm/isol/start', {
      method: 'POST',
      headers: authHeaders(true),
      body: JSON.stringify({ sender: viewerName, recipient, target_lang: targetLang }),
    });
    const d = await r.json().catch(() => ({}));
    if (!r.ok) {
      showToastError(d.detail || '1:1 ISOL MIC 시작 실패');
    }
    await refreshStatus();
  };

  const stopDmIsol = async () => {
    await fetch('/api/dm/isol/stop', { method: 'POST', headers: authHeaders() });
    await refreshStatus();
  };

  const sendCall = async () => {
    await fetch('/api/call', {
      method: 'POST',
      headers: authHeaders(true),
      body: JSON.stringify({ sender: viewerName, target: callTarget, message: callMessage }),
    });
    setCallDialogOpen(false);
  };

  const ackCall = async (callId: string) => {
    await fetch(`/api/call/${callId}/ack`, {
      method: 'POST',
      headers: authHeaders(true),
      body: JSON.stringify({ viewer_name: viewerName }),
    });
  };

  const addQuickMarker = async (label: string) => {
    await fetch('/api/marker', {
      method: 'POST',
      headers: authHeaders(true),
      body: JSON.stringify({ label, sender: viewerName }),
    });
  };

  const clearCue = async () => {
    await fetch('/api/cue/clear', { method: 'POST', headers: authHeaders() });
  };

  const copyTextSafe = (text: string) => {
    const fallbackCopy = () => {
      const ta = document.createElement('textarea');
      ta.value = text;
      ta.style.position = 'fixed';
      ta.style.opacity = '0';
      document.body.appendChild(ta);
      ta.select();
      try {
        document.execCommand('copy');
      } catch {
        // ignore
      }
      document.body.removeChild(ta);
    };
    if (navigator.clipboard && window.isSecureContext) {
      navigator.clipboard.writeText(text).catch(fallbackCopy);
    } else {
      fallbackCopy();
    }
  };

  const copyLanUrl = () => {
    copyTextSafe(status?.lan_url || window.location.origin);
    setCopiedLan(true);
    setTimeout(() => setCopiedLan(false), 2000);
  };

  const copyExternalUrl = () => {
    if (!status?.tunnel?.public_url) return;
    copyTextSafe(status.tunnel.public_url);
    setCopiedExt(true);
    setTimeout(() => setCopiedExt(false), 2000);
  };

  const filteredEvents = useMemo(() => {
    return events.filter((e) => {
      if (e.type === 'call' || e.type === 'marker') return true;
      if (e.type === 'chat') return selectedChannels.size === 0 && !selectedGroup;
      if (selectedGroup && !e.group_ids.includes(selectedGroup)) return false;
      if (selectedChannels.size > 0 && (!e.channel_id || !selectedChannels.has(e.channel_id))) return false;
      return true;
    });
  }, [events, selectedChannels, selectedGroup]);

  const chatEvents = useMemo(() => events.filter((e) => e.type === 'chat' || e.type === 'call' || e.type === 'marker'), [events]);

  // Transparent Multiviewer / OBS Overlay Route
  if (isOverlayRoute) {
    return <OverlayView events={events} cue={cue} />;
  }

  const opMicChannel = (config?.channels || []).find((c) => c.id === 'ch_op_mic') || null;
  const rxChannels = (config?.channels || []).filter((c) => c.id !== 'ch_op_mic' && c.direction === 'rx_clearcom');
  const txChannels = (config?.channels || []).filter((c) => c.id !== 'ch_op_mic' && c.direction !== 'rx_clearcom');
  const visibleRxChannels = hideDisabledChannels ? rxChannels.filter((c) => c.enabled) : rxChannels;
  const visibleTxChannels = hideDisabledChannels ? txChannels.filter((c) => c.enabled) : txChannels;
  const intercomChannels = (config?.channels || []).filter((c) => c.id !== 'ch_op_mic');
  const matrixHalf = Math.max(8, Math.floor(intercomChannels.length / 2));
  const activeChannels = (config?.channels || []).filter((c) => c.enabled);

  const renderEventCard = (evt: TimelineEvent) => {
    const orig = evt.corrected_text || evt.original_text;
    const trans = evt.translations[viewerLang] || Object.values(evt.translations)[0] || '';
    const isDraft = evt.status === 'draft';
    const ackCount = Object.keys(evt.call_acks || {}).length;

    return (
      <div
        key={evt.id}
        className={`evt-card ${isDraft ? 'draft' : ''} ${evt.type}`}
        style={{ borderLeftColor: evt.highlight_color || evt.channel_color }}
      >
        <div className="evt-header">
          <div className="evt-badges">
            <span style={{ color: evt.channel_color, fontWeight: 800, fontSize: 12 }}>{evt.channel_name}</span>
            {evt.channel_id === 'ch_op_mic' && <span className="pill kw">OP MIC</span>}
            {evt.direction === 'rx_clearcom' && <span className="pill rx">REMOTE RX</span>}
            {evt.direction === 'tx_laon' && <span className="pill tx">HOUSE TX</span>}
            {evt.sender && <span className="pill">{evt.sender}</span>}
            {evt.overlap_detected && <span className="pill overlap">OVERLAP</span>}
            {isDraft && <span className="pill overlap">LIVE...</span>}
            {evt.emojis.length > 0 && <span>{evt.emojis.join(' ')}</span>}
            {evt.matched_keywords.map((kw) => (
              <span key={kw} className="pill kw">{kw}</span>
            ))}
            {evt.triggered_actions.map((act, idx) => (
              <span key={idx} className="pill action">{act}</span>
            ))}
          </div>

          <div style={{ display: 'flex', alignItems: 'center', gap: 6, fontFamily: 'var(--mono)' }}>
            {evt.replay_clip_id && (
              <button
                className={`btn sm ${playingClip === evt.replay_clip_id ? 'active' : ''}`}
                title="방금 발화 원음 다시 듣기 (RAM Replay)"
                onClick={() => playReplay(evt.replay_clip_id!)}
              >
                <Play size={10} /> Replay
              </button>
            )}
            {evt.type === 'call' && evt.call_id && (
              <button className="btn sm success" onClick={() => ackCall(evt.call_id!)}>
                ACK ({ackCount})
              </button>
            )}
            {evt.latency_ms > 0 && <span style={{ fontSize: 10 }}>{evt.latency_ms}ms</span>}
            <span>{evt.timecode}</span>
          </div>
        </div>

        {/* Text body according to viewer display mode */}
        {displayMode === 'trans_only' ? (
          <div className="evt-primary" style={{ fontSize }}>{trans || orig}</div>
        ) : displayMode === 'orig_only' ? (
          <div className="evt-primary" style={{ fontSize }}>{orig}</div>
        ) : displayMode === 'trans_first' ? (
          <>
            {trans && <div className="evt-primary" style={{ fontSize }}>{trans}</div>}
            <div className={trans ? 'evt-secondary' : 'evt-primary'} style={{ fontSize: trans ? Math.max(12, Math.round(fontSize * 0.78)) : fontSize, color: trans ? 'var(--text-2)' : 'var(--text-0)' }}>
              {orig}
            </div>
          </>
        ) : (
          <>
            <div className="evt-primary" style={{ fontSize }}>{orig}</div>
            {trans && <div className="evt-secondary" style={{ fontSize: Math.max(13, Math.round(fontSize * 0.92)) }}>{trans}</div>}
          </>
        )}
      </div>
    );
  };

  const renderChannelItem = (ch: ChannelConfig) => {
    const m = meters[ch.id] || { db: -96, rms: 0, speaking: false, suppressed: false };
    const pct = dbToPercent(m.db);
    const isFilteredOut = selectedChannels.size > 0 && !selectedChannels.has(ch.id);

    return (
      <div
        key={ch.id}
        className={`ch-card ${m.speaking ? 'speaking' : ''} ${!ch.enabled || ch.muted || isFilteredOut ? 'dimmed' : ''}`}
        style={{ borderLeftColor: ch.color }}
      >
        <div className="ch-top">
          <div className="ch-name" onClick={() => toggleChannelFilter(ch.id)} title="클릭하여 타임라인 필터링">
            <span className="ch-code" style={{ background: ch.color }}>{ch.short_label}</span>
            <span>{ch.name}</span>
          </div>
          {isOperatorMode && (
            <button
              className="btn sm"
              style={{ padding: '2px 5px' }}
              onClick={() => toggleMute(ch.id)}
              title={ch.muted ? '음소거 해제' : '채널 음소거 (서버 전체)'}
            >
              {ch.muted ? <VolumeX size={11} color="#ef4444" /> : <Volume2 size={11} color="#94a3b8" />}
            </button>
          )}
        </div>
        <div className="meter-track">
          <div
            className="meter-fill"
            style={{
              width: `${pct}%`,
              background: m.db > -6 ? '#ef4444' : m.db > -18 ? '#f59e0b' : ch.color,
            }}
          />
        </div>
        <div className="ch-meta">
          <span>{ch.id === 'ch_op_mic' ? '전용 OP 마이크' : `In:${ch.physical_input ?? '-'}`} · {ch.source_lang.toUpperCase()}</span>
          <span>{m.suppressed ? 'BLEED CUT' : m.speaking ? 'TALK' : `${m.db > -80 ? m.db.toFixed(0) : '-∞'} dB`}</span>
        </div>
      </div>
    );
  };

  const clearSessionEvents = async () => {
    if (!window.confirm('현재 세션의 모든 자막·채팅·CALL 로그를 초기화할까요?')) return;
    try {
      const res = await fetch('/api/events', { method: 'DELETE', headers: authHeaders() });
      if (!res.ok) {
        const d = await res.json().catch(() => ({}));
        setToastError(d.detail || '타임라인 초기화 실패');
      }
    } catch {
      setToastError('서버 연결 오류');
    }
  };

  return (
    <div className="app-shell">
      {/* Top Broadcast Control Bar */}
      <header className="topbar">
        <div className="topbar-group">
          <div className="brand">
            <Radio size={18} color="#38bdf8" />
            <span>COMMSHUB</span>
            <span className="brand-badge">LIVE COMMS {matrixHalf}×{matrixHalf}</span>
          </div>

          <div className="timecode">{clock}</div>

          {isOperatorMode && (
            <div className="lan-pill" onClick={copyLanUrl} title="같은 Wi-Fi의 Windows PC·아이폰 브라우저에서 접속">
              {connected ? <Wifi size={12} color="#22c55e" /> : <WifiOff size={12} color="#ef4444" />}
              <span>{copiedLan ? 'LAN 주소 복사됨!' : `LAN: ${status?.lan_url || window.location.origin}`}</span>
              <Copy size={11} />
            </div>
          )}

          {isOperatorMode && status?.tunnel?.public_url && (
            <div
              className="lan-pill"
              style={{ borderColor: '#10b981', color: '#6ee7b7' }}
              onClick={copyExternalUrl}
              title="외부 5G·해외 스태프용 Cloudflare 공인 HTTPS 주소 복사"
            >
              <Globe size={12} color="#10b981" />
              <span>{copiedExt ? '외부 HTTPS 복사됨!' : status.tunnel.public_url.replace('https://', '')}</span>
              <Copy size={11} />
            </div>
          )}

          {cue.state && (
            <div className={`cue-hud ${cue.state}`}>
              <span>[{cue.state}]</span>
              <span style={{ overflow: 'hidden', textOverflow: 'ellipsis' }}>{cue.label}</span>
              {isOperatorMode && <X size={13} style={{ cursor: 'pointer', flexShrink: 0 }} onClick={clearCue} />}
            </div>
          )}

          {(status?.ai.local_stt.status === 'loading' || status?.ai.local_translator.status === 'loading') && (
            <span
              className="pill"
              style={{
                background: 'rgba(56,189,248,0.18)',
                color: '#7dd3fc',
                border: '1px solid rgba(56,189,248,0.45)',
                fontFamily: 'var(--mono)',
              }}
              title={status?.ai.local_stt.message || status?.ai.local_translator.message || 'AI 모델 준비 중'}
            >
              AI 모델 로드{' '}
              {status?.ai.local_stt.status === 'loading'
                ? `STT ${status.ai.local_stt.progress ?? 0}%`
                : `번역 ${status?.ai.local_translator.progress ?? 0}%`}
            </span>
          )}

          {aiReadyBanner && (
            <span
              className="pill"
              style={{
                background: 'rgba(34,197,94,0.2)',
                color: '#86efac',
                border: '1px solid rgba(34,197,94,0.5)',
              }}
            >
              ✅ AI 모델 준비 완료!
            </span>
          )}

          {toastError && (
            <span className="pill" style={{ background: 'rgba(239,68,68,0.22)', color: '#fca5a5', border: '1px solid #ef4444' }}>
              {toastError}
            </span>
          )}
        </div>

        <div className="topbar-group">
          {isOperatorMode ? (
            <>
              <button
                className={`btn ${status?.audio.operator_mic_running ? 'success' : ''}`}
                onClick={toggleOperatorMic}
                title="오퍼레이터 전용 마이크(OP-MIC) 독립 캡처 시작/정지 (8x8 1번 채널과 분리)"
              >
                {status?.audio.operator_mic_running ? <Mic size={14} /> : <MicOff size={14} />}
                {status?.audio.operator_mic_running ? 'OP 마이크 ON' : 'OP 마이크'}
              </button>

              <button
                className={`btn ${status?.audio.running ? 'success' : ''}`}
                onClick={toggleAudio}
                title={`인터콤 ${matrixHalf}×${matrixHalf} 메인 오디오 인터페이스 캡처 시작/정지`}
              >
                <Radio size={14} />
                {status?.audio.running ? `${matrixHalf}×${matrixHalf} LIVE (${status.audio.active_channels}ch)` : `인터콤 ${matrixHalf}×${matrixHalf}`}
              </button>

              <button
                className={`btn ${status?.simulator_running ? 'active' : ''}`}
                onClick={toggleSimulator}
                title="가상 인터콤 트래픽 시뮬레이터 실행"
              >
                {status?.simulator_running ? <Square size={12} /> : <Play size={12} />}
                {status?.simulator_running ? '시뮬레이션 중지' : '시뮬레이션'}
              </button>

              <button
                className={`btn ${status?.tunnel?.state === 'running' ? 'success' : status?.tunnel?.state === 'starting' ? 'active' : ''}`}
                onClick={toggleTunnel}
                title="Cloudflare Tunnel로 외부 접속용 공인 HTTPS 링크 생성/중지"
              >
                <Globe size={13} />
                {status?.tunnel?.state === 'running'
                  ? '외부 ON'
                  : status?.tunnel?.state === 'starting'
                    ? '링크 생성 중...'
                    : '외부 링크'}
              </button>
            </>
          ) : (
            <span className={`pill ${status?.audio.running || status?.audio.operator_mic_running ? 'tx' : ''}`} style={{ padding: '5px 10px', fontSize: 11 }}>
              <ShieldCheck size={12} />
              {status?.audio.running
                ? `VIEWER · ${matrixHalf}×${matrixHalf} LIVE (${status.audio.active_channels}ch)`
                : status?.audio.operator_mic_running
                  ? 'VIEWER · OP MIC LIVE'
                  : 'CREW VIEWER'}
            </span>
          )}

          <button className="btn danger" onClick={() => setCallDialogOpen(true)}>
            <AlertTriangle size={14} /> CALL
          </button>

          <a
            className="btn"
            href={`/overlay?lang=${viewerLang}&mode=${displayMode}${viewerToken ? `&pin_token=${encodeURIComponent(viewerToken)}` : ''}`}
            target="_blank"
            rel="noreferrer"
            style={{ textDecoration: 'none' }}
            title="OBS / 멀티뷰어용 투명 오버레이 새 창 열기"
          >
            <ExternalLink size={13} /> 오버레이
          </a>

          {!isLocalHost && (
            <button
              className="btn sm"
              onClick={() => {
                if (isOperatorMode) {
                  setIsOperatorMode(false);
                  setOperatorToken('');
                  sessionStorage.removeItem('ihub_op_token');
                  if (tab === 'settings') setTab('timeline');
                } else {
                  setUnlockPassword('');
                  setUnlockError('');
                  setUnlockModalOpen(true);
                }
              }}
              title={isOperatorMode ? '안전 뷰어 모드로 잠그기' : '비밀번호 입력 후 원격 오퍼레이터 모드 전환'}
            >
              {isOperatorMode ? <Unlock size={12} color="#f59e0b" /> : <Lock size={12} />}
              {isOperatorMode ? '오퍼레이터' : '뷰어 잠금'}
            </button>
          )}
        </div>
      </header>

      {/* Sub-navigation & Viewer Controls */}
      <div className="subbar">
        <div className="tabs">
          <button className={`btn sm ${tab === 'timeline' ? 'active' : ''}`} onClick={() => setTab('timeline')}><List size={13} /> 타임라인</button>
          <button className={`btn sm ${tab === 'columns' ? 'active' : ''}`} onClick={() => setTab('columns')}><Columns3 size={13} /> 컬럼 뷰</button>
          <button className={`btn sm ${tab === 'groups' ? 'active' : ''}`} onClick={() => setTab('groups')}><Layers size={13} /> 그룹 뷰</button>
          <button className={`btn sm ${tab === 'conversation' ? 'active' : ''}`} onClick={() => setTab('conversation')}><ArrowLeftRight size={13} /> Overseas ↔ Domestic</button>
          <button className={`btn sm ${tab === 'dm' ? 'active' : ''}`} onClick={() => setTab('dm')}>
            <MessageSquare size={13} /> 1:1 대화
            {unreadDmCount > 0 && (
              <span className="pill" style={{ background: '#ef4444', color: '#fff', padding: '0 5px', marginLeft: 2 }}>
                {unreadDmCount}
              </span>
            )}
          </button>
          {isOperatorMode && (
            <button className={`btn sm ${tab === 'settings' ? 'active' : ''}`} onClick={() => setTab('settings')}><Settings size={13} /> 설정 / AI / OSC</button>
          )}
          <button
            className={`btn sm mobile-only-btn ch-btn ${mobileDrawer === 'channels' ? 'active' : ''}`}
            onClick={() => setMobileDrawer(mobileDrawer === 'channels' ? null : 'channels')}
          >
            <Radio size={12} /> 채널({selectedChannels.size || '전체'})
          </button>
          <button
            className={`btn sm mobile-only-btn chat-btn ${mobileDrawer === 'chat' ? 'active' : ''}`}
            onClick={() => setMobileDrawer(mobileDrawer === 'chat' ? null : 'chat')}
          >
            <MessageSquare size={12} /> 채팅/로그
          </button>

          {(config?.groups || []).length > 0 && tab !== 'settings' && tab !== 'conversation' && (
            <select
              className="select"
              style={{ marginLeft: 8 }}
              value={selectedGroup}
              onChange={(e) => setSelectedGroup(e.target.value)}
            >
              <option value="">전체 그룹</option>
              {config?.groups.map((g) => (
                <option key={g.id} value={g.id}>{g.name}</option>
              ))}
            </select>
          )}
          {isOperatorMode && (tab === 'timeline' || tab === 'columns' || tab === 'groups') && (
            <button
              className="btn sm"
              style={{ marginLeft: 6 }}
              onClick={clearSessionEvents}
              title="현재 세션의 모든 자막·채팅·CALL 타임라인 초기화"
            >
              <Trash2 size={12} /> 클리어
            </button>
          )}
        </div>

        <div className="topbar-group">
          <input
            className="input"
            style={{ width: 118, fontSize: 11 }}
            value={viewerName}
            onChange={(e) => setViewerName(e.target.value)}
            title="내 크루 이름 (CALL Ack / Crew Chat 표시)"
          />
          <select className="select" value={viewerLang} onChange={(e) => setViewerLang(e.target.value)} title="내 번역 읽기 언어">
            <option value="ko">읽기: 한국어</option>
            <option value="en">Read: English</option>
            <option value="ja">読む: 日本語</option>
            <option value="zh">阅读: 中文</option>
          </select>
          <select className="select" value={displayMode} onChange={(e) => setDisplayMode(e.target.value as DisplayMode)}>
            <option value="trans_first">번역 우선</option>
            <option value="both">원문 우선</option>
            <option value="trans_only">번역만</option>
            <option value="orig_only">원문만</option>
          </select>
          <input
            type="range"
            min={12}
            max={48}
            value={fontSize}
            onChange={(e) => setFontSize(Number(e.target.value))}
            style={{ width: 70 }}
            title={`글자 크기: ${fontSize}px`}
          />
          <span style={{ fontSize: 11, fontFamily: 'var(--mono)', color: 'var(--text-2)', width: 32 }}>{fontSize}px</span>
        </div>
      </div>

      {/* Main Content Area */}
      {tab === 'settings' && config ? (
        <SettingsView
          config={config}
          status={status}
          operatorToken={operatorToken}
          onSaveConfig={saveConfig}
          onRefreshStatus={refreshStatus}
        />
      ) : tab === 'conversation' ? (
        <ConversationView
          viewerToken={viewerToken}
          operatorToken={operatorToken}
          items={convItems}
          onAddItem={(item) => setConvItems((prev) => [...prev.slice(-199), item])}
        />
      ) : tab === 'dm' ? (
        <DirectMessageView
          viewerName={viewerName}
          viewers={viewers}
          messages={dmMessages}
          isLocalHost={isLocalHost}
          hostLabel={status?.host_label || (status?.host_os === 'windows' ? 'Windows' : 'Mac')}
          dmIsol={status?.dm_isol || null}
          opMicMeter={meters['ch_op_mic']}
          onSendDM={sendDM}
          onStartIsol={startDmIsol}
          onStopIsol={stopDmIsol}
        />
      ) : (
        <div className="workspace">
          {/* Left Channel Rack + Dedicated OP-MIC */}
          <aside className="sidebar">
            <div className="panel-header">
              <span>RACK (OP + {intercomChannels.length}ch)</span>
              <div style={{ display: 'flex', gap: 4 }}>
                <button
                  className={`btn sm ${hideDisabledChannels ? 'active' : ''}`}
                  onClick={() => setHideDisabledChannels(!hideDisabledChannels)}
                  title="비활성 Spare 채널 숨기기/전체 보기"
                >
                  {hideDisabledChannels ? '활성만' : '전체'}
                </button>
                {selectedChannels.size > 0 && (
                  <button className="btn sm" onClick={() => setSelectedChannels(new Set())}>초기화</button>
                )}
              </div>
            </div>
            <div className="rack-scroll">
              {opMicChannel && (
                <>
                  <div className="rack-section-title">
                    <span>OPERATOR MIC (독립 할당)</span>
                    <span style={{ color: status?.audio.operator_mic_running ? '#22c55e' : 'var(--text-2)' }}>
                      {status?.audio.operator_mic_running ? 'ON AIR' : 'OFF'}
                    </span>
                  </div>
                  {renderChannelItem(opMicChannel)}
                </>
              )}

              <div className="rack-section-title" style={{ marginTop: 10 }}>
                <span>REMOTE / EXTERNAL RX ({visibleRxChannels.length}/{rxChannels.length})</span>
                {overlapActive && <span style={{ color: '#fcd34d' }}>OVERLAP</span>}
              </div>
              {visibleRxChannels.map(renderChannelItem)}

              <div className="rack-section-title" style={{ marginTop: 12 }}>
                <span>HOUSE / LOCAL TX ({visibleTxChannels.length}/{txChannels.length})</span>
              </div>
              {visibleTxChannels.map(renderChannelItem)}
            </div>

            {/* Connected LAN Viewers */}
            <div style={{ borderTop: '1px solid var(--border)', padding: '8px 10px', maxHeight: 130, overflowY: 'auto' }}>
              <div style={{ fontSize: 10, fontWeight: 800, color: 'var(--text-2)', display: 'flex', alignItems: 'center', gap: 5, marginBottom: 5 }}>
                <Users size={11} /> CONNECTED CREW ({viewers.length})
              </div>
              {viewers.map((v) => (
                <div key={v.id} style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', fontSize: 11, color: 'var(--text-1)', padding: '2px 0', gap: 4 }}>
                  <span style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{v.name}</span>
                  <span style={{ fontFamily: 'var(--mono)', fontSize: 9, color: v.is_local ? '#38bdf8' : '#10b981', flexShrink: 0 }}>
                    {v.mode === 'overlay' ? 'OVL' : v.role.toUpperCase()} · {v.ip.split('.').pop()}
                  </span>
                </div>
              ))}
            </div>
          </aside>

          {/* Center Timeline / Columns / Groups */}
          <main className="center-pane">
            {tab === 'timeline' && (
              <div className="timeline-scroll">
                {filteredEvents.length === 0 ? (
                  <div style={{ margin: 'auto', textAlign: 'center', color: 'var(--text-2)', maxWidth: 460 }}>
                    <Radio size={40} color="#38bdf8" style={{ opacity: 0.5, marginBottom: 12 }} />
                    <div style={{ fontSize: 15, fontWeight: 700, color: 'var(--text-0)', marginBottom: 6 }}>
                      CommsHub 인터콤 수신 대기 중
                    </div>
                    <div style={{ fontSize: 12, lineHeight: 1.6 }}>
                      상단의 <strong>[OP 마이크]</strong>로 바로 음성 번역기를 시작하거나,
                      <strong> [시뮬레이션]</strong> · <strong>[인터콤 {matrixHalf}×{matrixHalf}]</strong>로 다채널 인터콤 수신을 시작하세요.
                    </div>
                  </div>
                ) : (
                  filteredEvents.map(renderEventCard)
                )}
                <div ref={timelineEndRef} />
              </div>
            )}

            {tab === 'columns' && (
              <div className="columns-grid">
                {activeChannels.map((ch) => (
                  <div key={ch.id} className="col-lane">
                    <div className="panel-header" style={{ borderTop: `3px solid ${ch.color}` }}>
                      <span style={{ color: ch.color }}>{ch.short_label} · {ch.name}</span>
                      <span>{ch.source_lang.toUpperCase()}</span>
                    </div>
                    <div className="col-lane-body">
                      {events.filter((e) => e.channel_id === ch.id).slice(-40).map(renderEventCard)}
                    </div>
                  </div>
                ))}
              </div>
            )}

            {tab === 'groups' && (
              <div className="columns-grid">
                {(config?.groups || []).map((grp) => (
                  <div key={grp.id} className="col-lane">
                    <div className="panel-header" style={{ borderTop: `3px solid ${grp.color}` }}>
                      <span style={{ color: grp.color }}>{grp.name}</span>
                    </div>
                    <div className="col-lane-body">
                      {events.filter((e) => e.group_ids.includes(grp.id)).slice(-50).map(renderEventCard)}
                    </div>
                  </div>
                ))}
              </div>
            )}

            {/* ProdCom-style Hybrid Text Injection Bar */}
            <form className="input-bar" onSubmit={sendHybridText}>
              <select className="select" value={hybridChannelId} onChange={(e) => setHybridChannelId(e.target.value)} style={{ width: 170 }}>
                <option value="">채널 선택 (전역 채팅)</option>
                {(config?.channels || []).map((c) => (
                  <option key={c.id} value={c.id}>[{c.short_label}] {c.name}</option>
                ))}
              </select>
              <input
                className="input"
                style={{ flex: 1 }}
                placeholder="선택한 인터콤 채널에 텍스트 직접 입력 (자동 번역 + 키워드/OSC 트리거 적용)..."
                value={hybridText}
                onChange={(e) => setHybridText(e.target.value)}
              />
              <button className="btn primary" type="submit"><Send size={13} /> 전송</button>
              <button className="btn sm" type="button" onClick={() => setAutoScroll(!autoScroll)}>
                {autoScroll ? '자동스크롤 ON' : '스크롤 고정'}
              </button>
            </form>
          </main>

          {/* Right Pane: Crew Chat + Automation / Export */}
          <aside className="right-pane">
            <div className="right-section">
              <div className="panel-header">
                <span style={{ display: 'flex', alignItems: 'center', gap: 5 }}><MessageSquare size={12} /> CREW CHAT & CALLS</span>
                <button className="btn sm" onClick={() => addQuickMarker('SHOW CUE MARKER')}><Flag size={11} /> 마커</button>
              </div>
              <div className="log-scroll">
                {chatEvents.slice(-50).map((e) => (
                  <div key={e.id} style={{ background: 'var(--bg-2)', borderLeft: `3px solid ${e.channel_color}`, padding: '6px 8px', borderRadius: 5 }}>
                    <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: 10, color: 'var(--text-2)', marginBottom: 2 }}>
                      <strong>{e.sender || e.channel_name}</strong>
                      <span>{e.timecode}</span>
                    </div>
                    <div>{e.corrected_text || e.original_text}</div>
                  </div>
                ))}
              </div>
              <form onSubmit={sendCrewChat} style={{ padding: 8, borderTop: '1px solid var(--border)', display: 'flex', gap: 6 }}>
                <input
                  className="input"
                  style={{ flex: 1 }}
                  placeholder="크루 채팅 입력..."
                  value={chatText}
                  onChange={(e) => setChatText(e.target.value)}
                />
                <button className="btn sm primary" type="submit"><Send size={12} /></button>
              </form>
            </div>

            <div className="right-section" style={{ flex: 0.7 }}>
              <div className="panel-header">
                <span>OSC / MIDI / AUTOMATION LOG</span>
                <div style={{ display: 'flex', gap: 4 }}>
                  <a className="btn sm" href={`/api/export/txt${viewerToken ? `?pin_token=${encodeURIComponent(viewerToken)}` : ''}`} style={{ textDecoration: 'none' }} title="TXT 내보내기"><Download size={10} /> TXT</a>
                  <a className="btn sm" href={`/api/export/srt${viewerToken ? `?pin_token=${encodeURIComponent(viewerToken)}` : ''}`} style={{ textDecoration: 'none' }} title="SRT 자막 내보내기">SRT</a>
                  {isOperatorMode && (
                    <button
                      className="btn sm"
                      title="세션 로그 초기화"
                      onClick={clearSessionEvents}
                    >
                      <Trash2 size={10} />
                    </button>
                  )}
                </div>
              </div>
              <div className="log-scroll" style={{ fontFamily: 'var(--mono)', fontSize: 11 }}>
                {actionLog.length === 0 ? (
                  <div style={{ color: 'var(--text-2)' }}>키워드 감지 시 OSC / MIDI 송수신 로그가 여기에 표시됩니다.</div>
                ) : (
                  actionLog.slice().reverse().map((a) => (
                    <div key={a.id} style={{ color: a.ok ? '#c4b5fd' : '#fca5a5' }}>
                      [{a.timecode}] {a.kind}: {a.detail}
                    </div>
                  ))
                )}
              </div>
            </div>
          </aside>
        </div>
      )}

      {/* Mobile / Tablet Slide-Over Drawer for Channels & Crew Chat (iPhone/iPad UX) */}
      {mobileDrawer && (
        <div className="mobile-drawer-backdrop" onClick={() => setMobileDrawer(null)}>
          <div className="mobile-drawer-sheet" onClick={(e) => e.stopPropagation()}>
            <div className="panel-header">
              <span>{mobileDrawer === 'channels' ? '채널 필터 & 접속 크루' : 'CREW CHAT & LOG'}</span>
              <button className="btn sm" onClick={() => setMobileDrawer(null)}><X size={13} /></button>
            </div>
            {mobileDrawer === 'channels' ? (
              <>
                <div className="rack-scroll">
                  {selectedChannels.size > 0 && (
                    <button className="btn sm" style={{ alignSelf: 'flex-start' }} onClick={() => setSelectedChannels(new Set())}>
                      필터 초기화 (전체 보기)
                    </button>
                  )}
                  {opMicChannel && (
                    <>
                      <div className="rack-section-title"><span>OPERATOR MIC</span></div>
                      {renderChannelItem(opMicChannel)}
                    </>
                  )}
                  <div className="rack-section-title" style={{ marginTop: 8 }}><span>REMOTE RX ({visibleRxChannels.length}/{rxChannels.length})</span></div>
                  {visibleRxChannels.map(renderChannelItem)}
                  <div className="rack-section-title" style={{ marginTop: 8 }}><span>HOUSE TX ({visibleTxChannels.length}/{txChannels.length})</span></div>
                  {visibleTxChannels.map(renderChannelItem)}
                </div>
                <div style={{ borderTop: '1px solid var(--border)', padding: '8px 10px', maxHeight: 150, overflowY: 'auto' }}>
                  <div style={{ fontSize: 10, fontWeight: 800, color: 'var(--text-2)', marginBottom: 4 }}>CONNECTED CREW ({viewers.length})</div>
                  {viewers.map((v) => (
                    <div key={v.id} style={{ display: 'flex', justifyContent: 'space-between', fontSize: 11, padding: '2px 0' }}>
                      <span>{v.name}</span>
                      <span style={{ fontFamily: 'var(--mono)', fontSize: 10, color: v.is_local ? '#38bdf8' : '#10b981' }}>{v.role.toUpperCase()}</span>
                    </div>
                  ))}
                </div>
              </>
            ) : (
              <>
                <div className="log-scroll" style={{ flex: 1 }}>
                  {chatEvents.slice(-50).map((e) => (
                    <div key={e.id} style={{ background: 'var(--bg-2)', borderLeft: `3px solid ${e.channel_color}`, padding: '6px 8px', borderRadius: 5 }}>
                      <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: 10, color: 'var(--text-2)', marginBottom: 2 }}>
                        <strong>{e.sender || e.channel_name}</strong>
                        <span>{e.timecode}</span>
                      </div>
                      <div>{e.corrected_text || e.original_text}</div>
                    </div>
                  ))}
                </div>
                <form onSubmit={sendCrewChat} style={{ padding: 8, borderTop: '1px solid var(--border)', display: 'flex', gap: 6 }}>
                  <input className="input" style={{ flex: 1 }} placeholder="크루 채팅 입력..." value={chatText} onChange={(e) => setChatText(e.target.value)} />
                  <button className="btn sm primary" type="submit"><Send size={12} /></button>
                </form>
                <div style={{ padding: 8, borderTop: '1px solid var(--border)', display: 'flex', gap: 6, justifyContent: 'space-between' }}>
                  <button className="btn sm" onClick={() => addQuickMarker('SHOW CUE MARKER')}><Flag size={11} /> 마커</button>
                  <div style={{ display: 'flex', gap: 4 }}>
                    <a className="btn sm" href={`/api/export/txt${viewerToken ? `?pin_token=${encodeURIComponent(viewerToken)}` : ''}`} style={{ textDecoration: 'none' }}><Download size={10} /> TXT</a>
                    <a className="btn sm" href={`/api/export/srt${viewerToken ? `?pin_token=${encodeURIComponent(viewerToken)}` : ''}`} style={{ textDecoration: 'none' }}>SRT</a>
                  </div>
                </div>
              </>
            )}
          </div>
        </div>
      )}

      {/* Send CALL Dialog */}
      {callDialogOpen && (
        <div
          style={{ position: 'fixed', inset: 0, background: 'rgba(0,0,0,0.65)', zIndex: 9000, display: 'flex', alignItems: 'center', justifyContent: 'center' }}
          onClick={() => setCallDialogOpen(false)}
        >
          <div className="settings-card" style={{ width: 420 }} onClick={(e) => e.stopPropagation()}>
            <h3><AlertTriangle size={16} color="#ef4444" /> CALL 긴급 화면 호출 발사</h3>
            <div className="field">
              <label>호출 대상 (전체 또는 특정 크루)</label>
              <select className="select" value={callTarget} onChange={(e) => setCallTarget(e.target.value)}>
                <option value="ALL">ALL (연결된 모든 Mac/Windows/모바일 뷰어)</option>
                {viewers.map((v) => (
                  <option key={v.id} value={v.name}>{v.name} ({v.ip})</option>
                ))}
              </select>
            </div>
            <div className="field">
              <label>호출 메시지</label>
              <input className="input" value={callMessage} onChange={(e) => setCallMessage(e.target.value)} />
            </div>
            <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 8 }}>
              <button className="btn" onClick={() => setCallDialogOpen(false)}>취소</button>
              <button className="btn danger" onClick={sendCall}>CALL 발사!</button>
            </div>
          </div>
        </div>
      )}

      {/* Operator Unlock Password Modal */}
      {unlockModalOpen && (
        <div
          style={{ position: 'fixed', inset: 0, background: 'rgba(5, 8, 14, 0.78)', zIndex: 9600, display: 'flex', alignItems: 'center', justifyContent: 'center' }}
          onClick={() => setUnlockModalOpen(false)}
        >
          <form
            className="settings-card"
            style={{ width: 380, maxWidth: '92%' }}
            onClick={(e) => e.stopPropagation()}
            onSubmit={async (e) => {
              e.preventDefault();
              setUnlockError('');
              try {
                const res = await fetch('/api/auth/verify-operator', {
                  method: 'POST',
                  headers: { 'Content-Type': 'application/json' },
                  body: JSON.stringify({ password: unlockPassword }),
                });
                if (res.ok) {
                  const data = await res.json();
                  const tok = data.token || '';
                  setOperatorToken(tok);
                  if (tok) sessionStorage.setItem('ihub_op_token', tok);
                  if (data.config) setConfig(data.config);
                  setIsOperatorMode(true);
                  setUnlockModalOpen(false);
                  setUnlockPassword('');
                } else {
                  const data = await res.json().catch(() => ({}));
                  setUnlockError(data.detail || '비밀번호가 일치하지 않습니다.');
                }
              } catch {
                setUnlockError('서버 인증 요청에 실패했습니다.');
              }
            }}
          >
            <h3><Lock size={16} color="#f59e0b" /> 오퍼레이터 잠금 해제</h3>
            <div style={{ fontSize: 12, color: 'var(--text-2)' }}>
              원격에서 {status?.host_label || '호스트'} 서버의 오디오·설정을 제어하려면 오퍼레이터 비밀번호를 입력하세요. (호스트 설정 탭에서 변경 가능)
            </div>
            <div className="field">
              <label>비밀번호</label>
              <input
                className="input"
                type="password"
                autoFocus
                placeholder="비밀번호 입력 (기본값: 1234)"
                value={unlockPassword}
                onChange={(e) => setUnlockPassword(e.target.value)}
              />
            </div>
            {unlockError && <div style={{ fontSize: 12, color: '#f87171', fontWeight: 600 }}>{unlockError}</div>}
            <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 8 }}>
              <button type="button" className="btn" onClick={() => setUnlockModalOpen(false)}>취소</button>
              <button type="submit" className="btn primary">잠금 해제</button>
            </div>
          </form>
        </div>
      )}

      {/* Step 1: Room PIN Entry Gate (shown FIRST before Role Selection & blocks all data until verified) */}
      {pinGateOpen && (
        <div style={{ position: 'fixed', inset: 0, background: '#070a10', zIndex: 9900, display: 'flex', alignItems: 'center', justifyContent: 'center', padding: 16 }}>
          <form
            className="settings-card"
            style={{ width: 380, maxWidth: '100%' }}
            onSubmit={async (e) => {
              e.preventDefault();
              setPinError('');
              try {
                const res = await fetch('/api/auth/verify-pin', {
                  method: 'POST',
                  headers: { 'Content-Type': 'application/json' },
                  body: JSON.stringify({ pin: pinInput }),
                });
                if (res.ok) {
                  const data = await res.json();
                  const vTok = data.viewer_token || '';
                  viewerTokenRef.current = vTok;
                  setViewerToken(vTok);
                  if (vTok) sessionStorage.setItem('ihub_pin_token', vTok);
                  setPinGateOpen(false);
                  setPinInput('');
                  setWsReconnectNonce((n) => n + 1);
                } else {
                  const data = await res.json().catch(() => ({}));
                  setPinError(data.detail || '입장 PIN이 일치하지 않습니다.');
                }
              } catch {
                setPinError('서버 연결에 실패했습니다.');
              }
            }}
          >
            <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
              <Lock size={18} color="#38bdf8" />
              <h3 style={{ margin: 0 }}>COMMSHUB — 입장 PIN</h3>
            </div>
            <div style={{ fontSize: 12, color: 'var(--text-2)', lineHeight: 1.5 }}>
              허가된 크루만 입장할 수 있습니다. 오퍼레이터에게 전달받은 <strong>입장 PIN</strong>을 입력한 뒤 역할을 선택해 주세요.
            </div>
            <div className="field">
              <label>Room PIN</label>
              <input
                className="input"
                type="password"
                inputMode="numeric"
                autoFocus
                placeholder="입장 PIN 입력"
                style={{ fontSize: 18, letterSpacing: '0.2em', textAlign: 'center', padding: '10px 12px' }}
                value={pinInput}
                onChange={(e) => setPinInput(e.target.value)}
              />
            </div>
            {pinError && <div style={{ fontSize: 12, color: '#f87171', fontWeight: 600 }}>{pinError}</div>}
            <button type="submit" className="btn primary" style={{ justifyContent: 'center', padding: '10px 14px', fontSize: 14 }}>
              PIN 확인 후 입장
            </button>
          </form>
        </div>
      )}

      {/* Step 2: Remote LAN Crew Join Modal (shown ONLY after Room PIN passes) */}
      {!pinGateOpen && showJoinModal && (
        <div style={{ position: 'fixed', inset: 0, background: 'rgba(5, 8, 14, 0.85)', zIndex: 9500, display: 'flex', alignItems: 'center', justifyContent: 'center' }}>
          <div className="settings-card" style={{ width: 440, maxWidth: '92%' }}>
            <h3><Users size={16} color="#38bdf8" /> 크루 뷰어 입장 (Crew Viewer)</h3>
            <div style={{ fontSize: 12, color: 'var(--text-2)' }}>
              내 포지션/이름을 선택하면 Crew Chat과 CALL 확인(Ack)에 표시됩니다. (서버 설정은 안전하게 잠금 처리됩니다.)
            </div>
            <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6 }}>
              {['PD / 연출', 'TD / 기술', '카메라', '음향 / FOH', '조명', '무대감독', 'Windows 모니터'].map((preset) => (
                <button
                  key={preset}
                  className={`btn sm ${joinNameInput === preset ? 'active' : ''}`}
                  onClick={() => setJoinNameInput(preset)}
                >
                  {preset}
                </button>
              ))}
            </div>
            <div className="field">
              <label>크루 이름 / 포지션</label>
              <input
                className="input"
                placeholder="예: 카메라 2, FOH 김OO"
                value={joinNameInput}
                onChange={(e) => setJoinNameInput(e.target.value)}
              />
            </div>
            <div className="field">
              <label>번역 표시 언어</label>
              <select className="select" value={viewerLang} onChange={(e) => setViewerLang(e.target.value)}>
                <option value="ko">한국어 (Korean)</option>
                <option value="en">English</option>
                <option value="ja">日本語</option>
                <option value="zh">中文</option>
              </select>
            </div>
            <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 8 }}>
              <button
                className="btn primary"
                onClick={() => {
                  const finalName = joinNameInput.trim() || viewerName;
                  setViewerName(finalName);
                  localStorage.setItem('ihub_name', finalName);
                  localStorage.setItem('ihub_name_confirmed', '1');
                  setShowJoinModal(false);
                }}
              >
                뷰어로 입장
              </button>
            </div>
          </div>
        </div>
      )}

      {/* Full-Screen Red Flash CALL Alert Modal */}
      {activeCall && (
        <CallModal
          callEvent={activeCall}
          viewerName={viewerName}
          onAck={ackCall}
          onDismiss={() => setActiveCall(null)}
        />
      )}
    </div>
  );
};
