import React, { useEffect } from 'react';
import { AlertTriangle, CheckCircle2 } from 'lucide-react';
import { TimelineEvent } from '../types';

interface Props {
  callEvent: TimelineEvent;
  viewerName: string;
  onAck: (callId: string) => void;
  onDismiss: () => void;
}

export const CallModal: React.FC<Props> = ({ callEvent, viewerName, onAck, onDismiss }) => {
  const ackList = Object.keys(callEvent.call_acks || {});
  const alreadyAcked = ackList.includes(viewerName);

  useEffect(() => {
    // Audible two-tone intercom CALL chime via Web Audio API
    try {
      const ctx = new (window.AudioContext || (window as unknown as { webkitAudioContext: typeof AudioContext }).webkitAudioContext)();
      const playTone = (freq: number, start: number, dur: number) => {
        const osc = ctx.createOscillator();
        const gain = ctx.createGain();
        osc.type = 'triangle';
        osc.frequency.setValueAtTime(freq, ctx.currentTime + start);
        gain.gain.setValueAtTime(0.18, ctx.currentTime + start);
        gain.gain.exponentialRampToValueAtTime(0.001, ctx.currentTime + start + dur);
        osc.connect(gain);
        gain.connect(ctx.destination);
        osc.start(ctx.currentTime + start);
        osc.stop(ctx.currentTime + start + dur);
      };
      playTone(880, 0, 0.22);
      playTone(1174, 0.24, 0.28);
      return () => {
        ctx.close().catch(() => {});
      };
    } catch {
      return undefined;
    }
  }, [callEvent.id]);

  return (
    <div className="call-modal-backdrop">
      <div className="call-modal-box">
        <div style={{ display: 'flex', justifyContent: 'center', marginBottom: 12 }}>
          <AlertTriangle size={52} color="#f87171" />
        </div>
        <div style={{ fontFamily: 'var(--mono)', fontSize: 13, color: '#fca5a5', letterSpacing: '0.12em', fontWeight: 800 }}>
          INTERCOM CALL SIGNAL — TARGET: {callEvent.call_target || 'ALL'}
        </div>
        <h2 style={{ fontSize: 28, margin: '12px 0 8px', color: '#fff' }}>
          {callEvent.corrected_text || callEvent.original_text}
        </h2>
        <div style={{ fontSize: 14, color: '#cbd5e1', marginBottom: 20 }}>
          발신: <strong>{callEvent.sender}</strong> · {callEvent.timecode}
        </div>

        <div style={{ display: 'flex', gap: 10, justifyContent: 'center', marginBottom: 16 }}>
          <button
            className="btn success"
            style={{ fontSize: 16, padding: '12px 28px' }}
            onClick={() => {
              if (callEvent.call_id) onAck(callEvent.call_id);
              onDismiss();
            }}
          >
            <CheckCircle2 size={20} />
            {alreadyAcked ? '확인 완료 (닫기)' : 'ACK 확인 (알림 닫기)'}
          </button>
        </div>

        <div style={{ fontSize: 12, color: '#94a3b8' }}>
          확인 완료 ({ackList.length}명): {ackList.length > 0 ? ackList.join(', ') : '대기 중...'}
        </div>
      </div>
    </div>
  );
};
