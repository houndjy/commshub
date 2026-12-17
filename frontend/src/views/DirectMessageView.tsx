import React, { useEffect, useMemo, useRef, useState } from 'react';
import { MessageSquare, Mic, MicOff, Send, Users } from 'lucide-react';
import { DirectMessage, MeterInfo, ViewerInfo } from '../types';

interface Props {
  viewerName: string;
  viewers: ViewerInfo[];
  messages: DirectMessage[];
  isLocalHost: boolean;
  hostLabel?: string;
  dmIsol: { sender: string; recipient: string; target_lang: string } | null;
  opMicMeter?: MeterInfo;
  onSendDM: (recipient: string, text: string, targetLang: string) => Promise<void>;
  onStartIsol: (recipient: string, targetLang: string) => Promise<void>;
  onStopIsol: () => Promise<void>;
}

export const DirectMessageView: React.FC<Props> = ({
  viewerName,
  viewers,
  messages,
  isLocalHost,
  hostLabel = '호스트',
  dmIsol,
  opMicMeter,
  onSendDM,
  onStartIsol,
  onStopIsol,
}) => {
  // Unique online crew peers (excluding self & overlay sockets)
  const peers = useMemo(() => {
    const map = new Map<string, ViewerInfo>();
    for (const v of viewers) {
      if (v.mode === 'overlay' || !v.name || v.name === viewerName) continue;
      if (!map.has(v.name)) map.set(v.name, v);
    }
    // Also include anyone we already exchanged DMs with
    for (const m of messages) {
      const other = m.sender === viewerName ? m.recipient : m.sender;
      if (other && other !== viewerName && !map.has(other)) {
        map.set(other, { id: other, name: other, role: 'Offline', mode: 'dashboard', ip: '-', connected_ms: 0 });
      }
    }
    return Array.from(map.values());
  }, [viewers, messages, viewerName]);

  const [selectedPeer, setSelectedPeer] = useState<string>('');
  const [targetLang, setTargetLang] = useState<string>('');
  const [text, setText] = useState('');
  const [sending, setSending] = useState(false);
  const endRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    if (!selectedPeer && peers.length > 0) {
      setSelectedPeer(peers[0].name);
    }
  }, [peers, selectedPeer]);

  const thread = useMemo(() => {
    if (!selectedPeer) return [];
    return messages.filter(
      (m) =>
        (m.sender === viewerName && m.recipient === selectedPeer) ||
        (m.sender === selectedPeer && m.recipient === viewerName)
    );
  }, [messages, viewerName, selectedPeer]);

  useEffect(() => {
    endRef.current?.scrollIntoView({ behavior: 'smooth' });
  }, [thread.length, selectedPeer]);

  const dmIsolRef = useRef(dmIsol);
  const isLocalHostRef = useRef(isLocalHost);
  useEffect(() => {
    dmIsolRef.current = dmIsol;
    isLocalHostRef.current = isLocalHost;
  }, [dmIsol, isLocalHost]);

  // Safety guard: release ISOL when leaving 1:1 tab OR closing/reloading browser window
  useEffect(() => {
    const handleUnload = () => {
      if (isLocalHostRef.current && dmIsolRef.current) {
        fetch('/api/dm/isol/stop', { method: 'POST', keepalive: true }).catch(() => {});
      }
    };
    window.addEventListener('beforeunload', handleUnload);
    return () => {
      window.removeEventListener('beforeunload', handleUnload);
      if (isLocalHostRef.current && dmIsolRef.current) {
        onStopIsol().catch(() => {});
      }
    };
  }, []); // eslint-disable-line react-hooks/exhaustive-deps

  const isIsolActiveForPeer = Boolean(dmIsol && dmIsol.recipient === selectedPeer);

  const handleToggleIsol = async () => {
    if (!selectedPeer) return;
    if (isIsolActiveForPeer) {
      await onStopIsol();
    } else {
      await onStartIsol(selectedPeer, targetLang);
    }
  };

  const handleSelectPeer = (peerName: string) => {
    if (dmIsol && dmIsol.recipient !== peerName) {
      onStopIsol().catch(() => {});
    }
    setSelectedPeer(peerName);
  };

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!selectedPeer || !text.trim() || sending) return;
    setSending(true);
    try {
      await onSendDM(selectedPeer, text.trim(), targetLang);
      setText('');
    } finally {
      setSending(false);
    }
  };

  return (
    <div className="workspace">
      {/* Desktop Left Peer Selector */}
      <aside className="dm-sidebar">
        <div className="panel-header">
          <span style={{ display: 'flex', alignItems: 'center', gap: 5 }}><Users size={12} /> 1:1 대화 상대 ({peers.length})</span>
        </div>
        <div className="rack-scroll">
          {peers.length === 0 ? (
            <div style={{ fontSize: 12, color: 'var(--text-2)', padding: 10, lineHeight: 1.5 }}>
              현재 접속 중인 다른 크루가 없습니다. Windows PC나 아이폰으로 접속하면 여기에 표시됩니다.
            </div>
          ) : (
            peers.map((p) => {
              const count = messages.filter(
                (m) =>
                  (m.sender === p.name && m.recipient === viewerName) ||
                  (m.sender === viewerName && m.recipient === p.name)
              ).length;
              const active = selectedPeer === p.name;
              return (
                <button
                  key={p.name}
                  type="button"
                  onClick={() => handleSelectPeer(p.name)}
                  className={`ch-card ${active ? 'speaking' : ''}`}
                  style={{
                    textAlign: 'left',
                    cursor: 'pointer',
                    borderLeftColor: active ? '#38bdf8' : p.role === 'Offline' ? '#475569' : '#10b981',
                  }}
                >
                  <div className="ch-top">
                    <span style={{ fontSize: 12, fontWeight: 700, color: 'var(--text-0)' }}>{p.name}</span>
                    {count > 0 && <span className="pill rx">{count}</span>}
                  </div>
                  <div className="ch-meta">
                    <span>{p.role.toUpperCase()}</span>
                    <span>{p.ip}</span>
                  </div>
                </button>
              );
            })
          )}
        </div>
      </aside>

      {/* Right 1:1 Private Thread */}
      <main className="center-pane">
        {/* Mobile Compact Horizontal Peer Switcher (iPhone / narrow screens) */}
        <div className="dm-mobile-peers">
          <span style={{ fontSize: 11, color: 'var(--text-2)', fontWeight: 700, flexShrink: 0, display: 'flex', alignItems: 'center', gap: 4 }}>
            <Users size={12} /> 상대:
          </span>
          {peers.length === 0 ? (
            <span style={{ fontSize: 11, color: 'var(--text-2)' }}>접속 중인 다른 크루 없음</span>
          ) : (
            peers.map((p) => {
              const active = selectedPeer === p.name;
              const count = messages.filter(
                (m) =>
                  (m.sender === p.name && m.recipient === viewerName) ||
                  (m.sender === viewerName && m.recipient === p.name)
              ).length;
              return (
                <button
                  key={p.name}
                  type="button"
                  className={`btn sm ${active ? 'active' : ''}`}
                  style={{ flexShrink: 0, borderLeft: `3px solid ${p.role === 'Offline' ? '#475569' : '#10b981'}` }}
                  onClick={() => handleSelectPeer(p.name)}
                >
                  {p.name}
                  {count > 0 && <span className="pill rx" style={{ padding: '0 4px', marginLeft: 2 }}>{count}</span>}
                </button>
              );
            })
          )}
        </div>

        <div className="panel-header" style={{ padding: '10px 14px', flexWrap: 'wrap', gap: 8 }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
            <MessageSquare size={14} color="#38bdf8" />
            <strong style={{ fontSize: 13, color: 'var(--text-0)' }}>
              {selectedPeer ? `${viewerName} ↔ ${selectedPeer} (1:1 프라이빗)` : '대화 상대를 선택하세요'}
            </strong>
            <span style={{ fontSize: 11, color: 'var(--text-2)' }}>메인 인터콤 로그와 완전 격리</span>
          </div>

          <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
            {isLocalHost && selectedPeer && (
              <button
                type="button"
                className={`btn sm ${isIsolActiveForPeer ? 'danger' : ''}`}
                onClick={handleToggleIsol}
                title={`${hostLabel} 호스트 오퍼레이터 전용 ISOL MIC — 켜면 메인 타임라인으로 나가지 않고 이 1:1 상대에게만 음성 전사·번역 전송`}
              >
                {isIsolActiveForPeer ? <Mic size={13} /> : <MicOff size={13} />}
                {isIsolActiveForPeer
                  ? `● ISOL ON (→ ${selectedPeer}${opMicMeter?.speaking ? ' · TALK' : ''})`
                  : `ISOL MIC (${hostLabel} 전용)`}
              </button>
            )}

            <select
              className="select"
              value={targetLang}
              onChange={(e) => {
                const nextLang = e.target.value;
                setTargetLang(nextLang);
                if (isIsolActiveForPeer && selectedPeer) {
                  onStartIsol(selectedPeer, nextLang).catch(() => {});
                }
              }}
              title="상대방에게 보낼 자동 번역 언어"
            >
              <option value="">번역 없음 (원문만)</option>
              <option value="en">자동 번역 → English</option>
              <option value="ko">자동 번역 → 한국어</option>
              <option value="ja">자동 번역 → 日本語</option>
              <option value="zh">자동 번역 → 中文</option>
            </select>
          </div>
        </div>

        <div className="timeline-scroll">
          {!selectedPeer ? (
            <div style={{ margin: 'auto', textAlign: 'center', color: 'var(--text-2)', fontSize: 13 }}>
              좌측 접속 크루 목록에서 1:1 대화할 상대를 선택하세요.
            </div>
          ) : thread.length === 0 ? (
            <div style={{ margin: 'auto', textAlign: 'center', color: 'var(--text-2)', fontSize: 13 }}>
              <strong>{selectedPeer}</strong>님과의 1:1 대화 기록이 아직 없습니다.
            </div>
          ) : (
            thread.map((m) => {
              const mine = m.sender === viewerName;
              return (
                <div
                  key={m.id}
                  style={{
                    alignSelf: mine ? 'flex-end' : 'flex-start',
                    maxWidth: '78%',
                    background: mine ? 'rgba(14, 165, 233, 0.18)' : 'var(--bg-1)',
                    border: `1px solid ${mine ? '#0284c7' : 'var(--border)'}`,
                    borderRadius: 10,
                    padding: '9px 13px',
                  }}
                >
                  <div style={{ display: 'flex', justifyContent: 'space-between', gap: 12, fontSize: 10, color: 'var(--text-2)', marginBottom: 4 }}>
                    <strong>{m.sender}</strong>
                    <span style={{ fontFamily: 'var(--mono)' }}>{m.timecode}</span>
                  </div>
                  <div style={{ fontSize: 14, fontWeight: 600, color: '#fff', lineHeight: 1.4 }}>{m.text}</div>
                  {m.translated && (
                    <div style={{ fontSize: 13, color: '#7dd3fc', marginTop: 4, lineHeight: 1.4 }}>
                      {m.translated}
                    </div>
                  )}
                </div>
              );
            })
          )}
          <div ref={endRef} />
        </div>

        <form className="input-bar" onSubmit={handleSubmit}>
          <input
            className="input"
            style={{ flex: 1 }}
            disabled={!selectedPeer || sending}
            placeholder={selectedPeer ? `${selectedPeer}님에게 1:1 메시지 입력...` : '대화 상대를 먼저 선택하세요'}
            value={text}
            onChange={(e) => setText(e.target.value)}
          />
          <button className="btn primary" type="submit" disabled={!selectedPeer || sending}>
            <Send size={13} /> 전송
          </button>
        </form>
      </main>
    </div>
  );
};
