import { useEffect, useRef, useState } from 'react';
import { Camera, Images, Loader2, RotateCcw, Ruler, Scale, Trash2, TriangleAlert } from 'lucide-react';
import { ActionMenu, Button, Card, Disclosure } from './ui';
import { ApiImage } from './ApiMedia';
import { ClassBadge, HealthBadge } from './Status';
import { api } from '../lib/api';
import { fmtNum } from '../lib/format';

export function PhotoSlot({ fish, side, onDone, onBusyChange, onAnnounce, disabled, inputRef }) {
  const photo = fish.photos.find((p) => p.side === side);
  const [busy, setBusy] = useState(false);
  const [previewUrl, setPreviewUrl] = useState(null);
  const [err, setErr] = useState(null);
  const id = `ph-${fish.id}-${side}`;

  useEffect(() => () => {
    if (previewUrl) URL.revokeObjectURL(previewUrl);
  }, [previewUrl]);

  const uploadFile = async (file) => {
    if (!file) return;
    const objUrl = URL.createObjectURL(file);
    setPreviewUrl(objUrl);
    setBusy(true);
    onBusyChange?.(true);
    onAnnounce?.(`Screening Fish ${fish.code} side ${side}…`);
    setErr(null);
    const fd = new FormData();
    fd.append('file', file);
    try {
      const r = await api.form(`/api/fish/${fish.id}/photos/${side}`, fd);
      const ph = r?.fish?.photos?.find((x) => x.side === side);
      if (ph && !ph.ok) onAnnounce?.(`Fish ${fish.code} side ${side}: retake needed. ${ph.reasons.join(' ')}`);
      else if (ph?.top) onAnnounce?.(`Fish ${fish.code} side ${side} screened: ${ph.top.cls} ${Math.round(ph.top.conf * 100)}%.`);
      else onAnnounce?.(`Fish ${fish.code} side ${side} screened.`);
      onDone(r);
    } catch (ex) {
      setErr(ex.message);
      onAnnounce?.(`Fish ${fish.code} side ${side}: upload failed. ${ex.message}`);
    } finally {
      setBusy(false);
      onBusyChange?.(false);
      setPreviewUrl((cur) => {
        if (cur) URL.revokeObjectURL(cur);
        return null;
      });
    }
  };

  const uploadFromInput = async (e) => {
    const file = e.target.files?.[0];
    e.target.value = '';
    await uploadFile(file);
  };

  const previewBody = (
    <>
      {previewUrl ? (
        <img src={previewUrl} alt={`Uploading Fish ${fish.code} side ${side}`} />
      ) : photo ? (
        <ApiImage src={photo.annotated_url || photo.url} alt={`Fish ${fish.code} side ${side}`} loading="lazy" />
      ) : (
        <span className="ph-inner"><Camera size={26} aria-hidden="true" /><span>Side {side}</span><small>Tap to take photo</small></span>
      )}
      {busy && <span className="photo-busy"><Loader2 size={22} className="spin" aria-hidden="true" />Checking and screening…</span>}
    </>
  );

  return (
    <div className={`photo-slot ${photo ? (photo.ok ? 'ok' : 'bad') : ''}`}>
      <label htmlFor={id} className="photo-drop">
        <input ref={inputRef} id={id} type="file" accept="image/*" capture="environment" onChange={uploadFromInput} disabled={busy || disabled} />
        {previewBody}
      </label>
      {photo && (
        <div className="photo-meta">
          <span className="xs"><strong>Side {side}</strong>{photo.length_cm != null && ` · L ${fmtNum(photo.length_cm)} cm`}
            {photo.top && ` · ${photo.top.cls} ${Math.round(photo.top.conf * 100)}%`}</span>
          {!disabled && (
            <label htmlFor={id} className="btn sm ghost"><RotateCcw size={14} aria-hidden="true" />Retake</label>
          )}
        </div>
      )}
      {err && <p className="xs tone-critical">{err}</p>}
    </div>
  );
}

// Failure reasons stored by the retired sampling-board check (legacy draft rounds). The photo just needs a retake now.
const RETIRED_BOARD_REASONS = ['Board marker missing', 'No fish outline found on the board', 'Fish outline too small', 'Fish touches the board edge'];
const photoReasons = (p) => (p.reasons.some((r) => RETIRED_BOARD_REASONS.some((x) => r.startsWith(x)))
  ? 'It was checked with an older version of the app; retake it to screen it.'
  : p.reasons.join(' '));

/** Photo-check results for both sides, spanning the full card width under the photo tiles. */
export function PhotoChecks({ fish }) {
  const failed = ['A', 'B'].map((side) => fish.photos.find((p) => p.side === side)).filter((p) => p && !p.ok);
  const notes = fish.photos.filter((p) => p.ok && p.reasons.length > 0);
  if (!failed.length && !notes.length) return null;
  return (
    <div className="photo-checks">
      {failed.map((p) => (
        <div key={p.side} className="photo-fail">
          <TriangleAlert size={16} aria-hidden="true" />
          <div><strong>Side {p.side}: retake needed.</strong> {photoReasons(p)}</div>
        </div>
      ))}
      {notes.map((p) => <p key={p.side} className="xs muted">Side {p.side}: {p.reasons.join(' ')}</p>)}
    </div>
  );
}

/** Size and condition from the manual ruler and scale values (photo values only on rounds from the board era). */
export function Measure({ fish }) {
  const length = fish.ruler_length_cm ?? fish.length_cm;
  const weight = fish.scale_weight_g ?? fish.est_weight_g;
  if (length == null && weight == null) return null;
  return (
    <dl className="measure">
      <div><dt>Length</dt><dd>{length != null ? `${fmtNum(length)} cm` : '—'}</dd></div>
      <div><dt>{fish.scale_weight_g == null && weight != null ? 'Est. weight' : 'Weight'}</dt>
        <dd>{weight != null ? `${fmtNum(weight, 0)} g` : '—'}</dd></div>
      <div><dt>K</dt><dd>{fmtNum(fish.k, 2)}</dd></div>
    </dl>
  );
}

export default function FishCapture({
  fish, onChange, onDelete, onAnnounce, showSideBPrompt = false, onReroute, rerouting = false,
}) {
  const [vals, setVals] = useState({ scale_weight_g: fish.scale_weight_g ?? '', ruler_length_cm: fish.ruler_length_cm ?? '' });
  const [busySides, setBusySides] = useState({ A: false, B: false });
  const sideBRef = useRef(null);
  const uploading = busySides.A || busySides.B;
  const setSideBusy = (side, isBusy) =>
    setBusySides((prev) => (prev[side] === isBusy ? prev : { ...prev, [side]: isBusy }));
  const save = async (k) => {
    const v = vals[k] === '' ? null : Number(vals[k]);
    if (v === (fish[k] ?? null)) return;
    try { onChange(await api.patch(`/api/fish/${fish.id}`, { [k]: v })); } catch { /* shown on next load */ }
  };
  const manualMeta = [
    fish.scale_weight_g != null && `${fmtNum(fish.scale_weight_g, 0)} g`,
    fish.ruler_length_cm != null && `${fmtNum(fish.ruler_length_cm)} cm`,
  ].filter(Boolean).join(' · ') || 'Scale weight, ruler length';

  const sideA = fish.photos.find((p) => p.side === 'A');
  const sideB = fish.photos.find((p) => p.side === 'B');
  const needsSideB = showSideBPrompt && Boolean(sideA?.ok) && !sideB && !uploading;
  const captureId = sideA?.capture?.id;

  return (
    <Card id={`fish-${fish.id}`} className="fish-card" title={`Fish ${fish.code}`}
      actions={<ActionMenu label={`More for fish ${fish.code}`} items={[{ label: 'Remove fish', icon: Trash2, danger: true, onClick: onDelete }]} />}>
      {needsSideB && (
        <div className="smart-sideb-banner" role="status">
          <div>
            <strong>1 fish detected — Add Side B (other side) photo</strong>
            <p className="xs muted">Flip the fish over so both sides are screened together.</p>
          </div>
          <Button type="button" className="primary sm" icon={Camera} onClick={() => sideBRef.current?.click()}>
            Add Side B photo
          </Button>
        </div>
      )}
      <div className="photo-pair">
        <PhotoSlot fish={fish} side="A" onDone={(r) => onChange(r.fish)} onBusyChange={(b) => setSideBusy('A', b)} onAnnounce={onAnnounce} />
        <PhotoSlot fish={fish} side="B" inputRef={sideBRef} onDone={(r) => onChange(r.fish)} onBusyChange={(b) => setSideBusy('B', b)} onAnnounce={onAnnounce} />
      </div>
      <PhotoChecks fish={fish} />
      {!uploading && fish.photos.some((p) => p.ok) && (
        <div className="fish-result">
          <div className="row wrap gap-s">
            <ClassBadge cls={fish.cls} conf={fish.conf} />
            <HealthBadge value={fish.status} />
            {fish.sides < 2 && <span className="tag warn">{fish.sides} of 2 photos</span>}
          </div>
          <Measure fish={fish} />
          {fish.reasons.length > 0 && <ul className="reasons">{fish.reasons.map((r) => <li key={r}>{r}</li>)}</ul>}
        </div>
      )}
      <Disclosure card={false} className="manual" summary="Manual measurements (optional)" meta={manualMeta}>
        <div className="form-grid two compact">
          <label className="field">
            <span className="label-text"><Scale size={14} aria-hidden="true" /> Scale weight (g)</span>
            <input className="input" type="number" inputMode="decimal" min="0" step="0.1" value={vals.scale_weight_g}
              onChange={(e) => setVals({ ...vals, scale_weight_g: e.target.value })} onBlur={() => save('scale_weight_g')} />
          </label>
          <label className="field">
            <span className="label-text"><Ruler size={14} aria-hidden="true" /> Ruler total length (cm)</span>
            <input className="input" type="number" inputMode="decimal" min="0" step="0.1" value={vals.ruler_length_cm}
              onChange={(e) => setVals({ ...vals, ruler_length_cm: e.target.value })} onBlur={() => save('ruler_length_cm')} />
          </label>
        </div>
      </Disclosure>
      {onReroute && captureId && !sideB && (
        <div className="smart-override">
          <span className="xs subtle">Not right?</span>
          <Button type="button" className="ghost sm" icon={Images} busy={rerouting}
            onClick={() => onReroute(captureId, 'batch')}>
            Switch to group photo
          </Button>
        </div>
      )}
    </Card>
  );
}
