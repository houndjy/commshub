import React, { useState } from 'react';
import { ArrowLeftRight, Send } from 'lucide-react';

export interface ConvItem {
  id: string;
  side: 'left' | 'right';
  original: string;
  translated: string;
  engine: string;
  ts: string;
}

interface Props {
  viewerToken?: string;
  operatorToken?: string;
  items: ConvItem[];
  onAddItem: (item: ConvItem) => void;
}

export const ConversationView: React.FC<Props> = ({ viewerToken = '', operatorToken = '', items, onAddItem }) => {
  const [leftLang, setLeftLang] = useState('en');
  const [rightLang, setRightLang] = useState('ko');
  const [leftInput, setLeftInput] = useState('');
  const [rightInput, setRightInput] = useState('');
  const [busy, setBusy] = useState(false);
  const [errMsg, setErrMsg] = useState('');

  const sendLine = async (side: 'left' | 'right') => {
    const text = (side === 'left' ? leftInput : rightInput).trim();
    if (!text || busy) return;
    setBusy(true);
    setErrMsg('');
    try {
      const src = side === 'left' ? leftLang : rightLang;
      const tgt = side === 'left' ? rightLang : leftLang;
      const headers: Record<string, string> = { 'Content-Type': 'application/json' };
      if (viewerToken) headers['X-Viewer-Token'] = viewerToken;
      if (operatorToken) headers['X-Operator-Token'] = operatorToken;
      const res = await fetch('/api/conversation/translate', {
        method: 'POST',
        headers,
        body: JSON.stringify({ text, source_lang: src, target_lang: tgt, speaker: side }),
      });
      if (!res.ok) {
        const err = await res.json().catch(() => ({}));
        setErrMsg(err.detail || `번역 요청 실패 (${res.status})`);
        return;
      }
      const data = await res.json();
      onAddItem({
        id: `${Date.now()}`,
        side,
        original: data.original || text,
        translated: data.translated || '',
        engine: data.engine || '',
        ts: new Date().toLocaleTimeString(),
      });
      if (side === 'left') setLeftInput('');
      else setRightInput('');
    } catch {
      setErrMsg('서버와 통신할 수 없습니다.');
    } finally {
      setBusy(false);
    }
  };

  return (
    <div style={{ flex: 1, display: 'flex', flexDirection: 'column', overflow: 'hidden' }}>
      <div style={{ padding: '10px 16px', borderBottom: '1px solid var(--border)', display: 'flex', alignItems: 'center', justifyContent: 'space-between', background: 'var(--bg-1)' }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
          <ArrowLeftRight size={16} color="#38bdf8" />
          <strong style={{ fontSize: 13 }}>Overseas ↔ Domestic 양방향 통역</strong>
          <span style={{ fontSize: 11, color: 'var(--text-2)' }}>해외 제작팀 ↔ 국내 제작팀 즉석 분할 통역 화면</span>
          {errMsg && <span className="pill" style={{ background: 'rgba(239,68,68,0.2)', color: '#fca5a5' }}>{errMsg}</span>}
        </div>
        <div style={{ display: 'flex', gap: 8, alignItems: 'center' }}>
          <select className="select" value={leftLang} onChange={(e) => setLeftLang(e.target.value)}>
            <option value="en">Left: English</option>
            <option value="ja">Left: 日本語</option>
            <option value="zh">Left: 中文</option>
            <option value="ko">Left: 한국어</option>
          </select>
          <span style={{ color: 'var(--text-2)' }}>↔</span>
          <select className="select" value={rightLang} onChange={(e) => setRightLang(e.target.value)}>
            <option value="ko">Right: 한국어</option>
            <option value="en">Right: English</option>
            <option value="ja">Right: 日本語</option>
            <option value="zh">Right: 中文</option>
          </select>
        </div>
      </div>

      <div className="conv-grid">
        {/* Left Overseas Engineer */}
        <div className="conv-pane" style={{ borderTop: '3px solid #38bdf8' }}>
          <div style={{ fontSize: 12, fontWeight: 700, color: '#38bdf8' }}>OVERSEAS ENGINEER ({leftLang.toUpperCase()})</div>
          <div style={{ flex: 1, overflowY: 'auto', display: 'flex', flexDirection: 'column', gap: 10 }}>
            {items.map((it) => (
              <div
                key={it.id}
                style={{
                  background: it.side === 'left' ? 'rgba(56,189,248,0.14)' : 'var(--bg-2)',
                  borderRadius: 8,
                  padding: '10px 14px',
                }}
              >
                <div style={{ fontSize: 11, color: 'var(--text-2)', marginBottom: 4 }}>{it.ts} · {it.engine}</div>
                <div style={{ fontSize: 20, fontWeight: 700, color: '#fff' }}>
                  {it.side === 'left' ? it.original : it.translated}
                </div>
                <div style={{ fontSize: 14, color: '#94a3b8', marginTop: 4 }}>
                  {it.side === 'left' ? it.translated : it.original}
                </div>
              </div>
            ))}
          </div>
          <form
            onSubmit={(e) => {
              e.preventDefault();
              sendLine('left');
            }}
            style={{ display: 'flex', gap: 8 }}
          >
            <input
              className="input"
              style={{ flex: 1, fontSize: 14, padding: '9px 12px' }}
              placeholder={`Type in ${leftLang.toUpperCase()}...`}
              value={leftInput}
              onChange={(e) => setLeftInput(e.target.value)}
            />
            <button className="btn primary" type="submit" disabled={busy}>
              <Send size={14} /> 전송
            </button>
          </form>
        </div>

        {/* Right Domestic Crew */}
        <div className="conv-pane" style={{ borderTop: '3px solid #10b981' }}>
          <div style={{ fontSize: 12, fontWeight: 700, color: '#10b981' }}>DOMESTIC CREW ({rightLang.toUpperCase()})</div>
          <div style={{ flex: 1, overflowY: 'auto', display: 'flex', flexDirection: 'column', gap: 10 }}>
            {items.map((it) => (
              <div
                key={it.id}
                style={{
                  background: it.side === 'right' ? 'rgba(16,185,129,0.14)' : 'var(--bg-2)',
                  borderRadius: 8,
                  padding: '10px 14px',
                }}
              >
                <div style={{ fontSize: 11, color: 'var(--text-2)', marginBottom: 4 }}>{it.ts} · {it.engine}</div>
                <div style={{ fontSize: 20, fontWeight: 700, color: '#fff' }}>
                  {it.side === 'right' ? it.original : it.translated}
                </div>
                <div style={{ fontSize: 14, color: '#94a3b8', marginTop: 4 }}>
                  {it.side === 'right' ? it.translated : it.original}
                </div>
              </div>
            ))}
          </div>
          <form
            onSubmit={(e) => {
              e.preventDefault();
              sendLine('right');
            }}
            style={{ display: 'flex', gap: 8 }}
          >
            <input
              className="input"
              style={{ flex: 1, fontSize: 14, padding: '9px 12px' }}
              placeholder={`${rightLang.toUpperCase()} 입력...`}
              value={rightInput}
              onChange={(e) => setRightInput(e.target.value)}
            />
            <button className="btn success" type="submit" disabled={busy}>
              <Send size={14} /> 전송
            </button>
          </form>
        </div>
      </div>
    </div>
  );
};
