import React, { useEffect } from 'react';
import { CueStatus, DisplayMode, TimelineEvent } from '../types';

interface Props {
  events: TimelineEvent[];
  cue: CueStatus;
}

/**
 * Transparent Multiviewer / OBS / vMix Browser Source Overlay
 * URL example: /overlay?channels=ch_rx_1,ch_rx_2&lang=ko&mode=trans_first&lines=4&font=26
 */
export const OverlayView: React.FC<Props> = ({ events, cue }) => {
  const params = new URLSearchParams(window.location.search);
  const channelFilter = (params.get('channels') || '')
    .split(',')
    .map((s) => s.trim())
    .filter(Boolean);
  const lang = params.get('lang') || 'ko';
  const mode = (params.get('mode') as DisplayMode) || 'trans_first';
  const maxLines = Math.max(1, Math.min(12, Number(params.get('lines') || 4)));
  const fontSize = Math.max(14, Math.min(72, Number(params.get('font') || 26)));

  useEffect(() => {
    document.body.classList.add('overlay-body');
    return () => document.body.classList.remove('overlay-body');
  }, []);

  const filtered = events
    .filter((e) => e.type === 'transcript' || e.type === 'call')
    .filter((e) => channelFilter.length === 0 || (e.channel_id && channelFilter.includes(e.channel_id)))
    .slice(-maxLines);

  return (
    <div className="overlay-root">
      {cue.state && (
        <div
          className={`cue-hud ${cue.state}`}
          style={{ alignSelf: 'flex-start', fontSize: Math.max(14, fontSize * 0.65), padding: '6px 16px', maxWidth: '90vw' }}
        >
          <span>[{cue.state}]</span>
          <span>{cue.channel}: {cue.label}</span>
        </div>
      )}

      {filtered.map((evt) => {
        const orig = evt.corrected_text || evt.original_text;
        const trans = evt.translations[lang] || Object.values(evt.translations)[0] || '';
        return (
          <div
            key={evt.id}
            className="overlay-line"
            style={{ borderLeftColor: evt.highlight_color || evt.channel_color }}
          >
            <div style={{ display: 'flex', alignItems: 'center', gap: 10, marginBottom: 4, fontSize: Math.max(12, fontSize * 0.5) }}>
              <span style={{ color: evt.channel_color, fontWeight: 800, fontFamily: 'var(--mono)' }}>
                {evt.channel_name}
              </span>
              <span style={{ color: '#94a3b8', fontFamily: 'var(--mono)' }}>{evt.timecode}</span>
              {evt.emojis.length > 0 && <span>{evt.emojis.join(' ')}</span>}
              {evt.status === 'draft' && <span style={{ color: '#fcd34d' }}>LIVE...</span>}
            </div>

            {mode === 'trans_only' ? (
              <div style={{ fontSize, fontWeight: 700, color: '#fff' }}>{trans || orig}</div>
            ) : mode === 'orig_only' ? (
              <div style={{ fontSize, fontWeight: 700, color: '#fff' }}>{orig}</div>
            ) : mode === 'trans_first' ? (
              <>
                {trans && <div style={{ fontSize, fontWeight: 700, color: '#fff' }}>{trans}</div>}
                <div style={{ fontSize: Math.round(fontSize * 0.72), color: '#cbd5e1', marginTop: 2 }}>{orig}</div>
              </>
            ) : (
              <>
                <div style={{ fontSize, fontWeight: 700, color: '#fff' }}>{orig}</div>
                {trans && <div style={{ fontSize: Math.round(fontSize * 0.85), color: '#7dd3fc', marginTop: 2 }}>{trans}</div>}
              </>
            )}
          </div>
        );
      })}
    </div>
  );
};
