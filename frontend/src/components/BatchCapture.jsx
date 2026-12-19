import { useEffect, useState } from 'react';
import { Camera, Fish, Loader2, Trash2 } from 'lucide-react';
import { Button, Disclosure, Notice } from './ui';
import { ApiImage } from './ApiMedia';
import { TilapiaBadge } from './Status';
import HandCount from './HandCount';
import { api } from '../lib/api';
import { BATCH_SCREENING_NOTE, batchReasons, formatBatchAnswer } from '../lib/batchPostProcess';

const INPUT_ID = 'batch-photo-input';

/** Fish of one batch photo, in photo order (#1, #2, …), from the round as stored. */
export function batchFish(round, batchId) {
  return round.fish
    .map((f) => ({ f, b: f.photos.find((p) => p.batch?.id === batchId)?.batch }))
    .filter((x) => x.b)
    .sort((x, y) => x.b.index - y.b.index);
}

export function answerOf(batch) {
  return formatBatchAnswer(batch);
}

/**
 * One group/batch photo: "N tilapia counted", the annotated photo (or raw fallback for legacy v1.1.0),
 * inline HandCount comparison, and the numbered list (#1 · Tilapia · 87%).
 * Per-fish deletion is omitted so the photo's count always matches its numbered outlines.
 */
export function BatchResult({
  round, batch, latest, onDelete, deleting, onRound, onAnnounce, onReroute, rerouting, readOnly = false,
}) {
  const fish = batchFish(round, batch.id);
  const notes = batchReasons(batch.reasons);
  const totalMs = batch.inference_ms?.total;
  const imgSrc = batch.annotated_url || batch.raw_url;
  return (
    <div className="batch-result">
      <div className="row-between wrap gap-s">
        <p className={`batch-answer ${latest ? 'lg' : ''}`}>{answerOf(batch)}</p>
        {totalMs != null && <span className="xs subtle">{(totalMs / 1000).toFixed(2)} s</span>}
      </div>
      {imgSrc ? (
        // Older v1.1.0 batches drawn with screening colours come without an annotated photo: show the raw photo.
        <ApiImage className="batch-photo" src={imgSrc} alt={`Batch photo ${batch.n}: ${answerOf(batch)}`}
          loading="lazy" />
      ) : null}
      {notes.length ? <p className="xs muted">{notes.join(' ')}</p> : null}
      <HandCount roundId={round.id} batch={batch} onRound={onRound} onAnnounce={onAnnounce} />
      {fish.length ? (
        <Disclosure summary={`Fish list (${fish.length})`} defaultOpen={latest} card={false} className="batch-list">
          <ol className="batch-fish">
            {fish.map(({ f, b }) => (
              <li key={f.id}>
                <span className="batch-num">#{b.index}</span>
                <TilapiaBadge conf={b.seg_conf} />
              </li>
            ))}
          </ol>
        </Disclosure>
      ) : null}
      {!readOnly && (onDelete || onReroute) && (
        <div className="row wrap gap-s">
          {onDelete && (
            <Button className="ghost sm" icon={Trash2} busy={deleting} onClick={() => onDelete(batch)}>
              Delete group photo {batch.n}
            </Button>
          )}
          {onReroute && (
            <div className="smart-override">
              <span className="xs subtle">Not right?</span>
              <Button type="button" className="ghost sm" icon={Fish} busy={rerouting}
                onClick={() => onReroute(batch.id, 'single')}>
                Switch to single fish
              </Button>
            </div>
          )}
        </div>
      )}
    </div>
  );
}

/** Every batch photo of a completed count-only round, newest first, with live HandCount editing. */
export function BatchResults({ round, onRound, onAnnounce }) {
  const batches = [...(round.batches || [])].reverse();
  const total = batches.reduce((n, b) => n + (Number(b.fish_count) || 0), 0);
  return (
    <section className="card batch-capture" aria-labelledby="batch-results-title">
      <h2 id="batch-results-title">Batch photos</h2>
      <p className="batch-answer lg">{formatBatchAnswer({ fish_count: total })}</p>
      <p className="small muted">{BATCH_SCREENING_NOTE}</p>
      {batches.length ? batches.map((b, i) => (
        <BatchResult
          key={b.id}
          round={round}
          batch={b}
          latest={i === 0}
          readOnly
          onRound={onRound}
          onAnnounce={onAnnounce}
        />
      )) : <p className="muted">No batch photos in this round.</p>}
    </section>
  );
}

/**
 * Legacy batch photo mode: one photo of many tilapia. Every fish is identified, counted, outlined and numbered.
 * No lesion screening here: visual lesion screening is done in Single fish mode.
 */
export default function BatchCapture({ round, onRound, onAnnounce }) {
  const [busy, setBusy] = useState(false);
  const [previewUrl, setPreviewUrl] = useState(null);
  const [deleting, setDeleting] = useState(null);
  const [err, setErr] = useState(null);
  const batches = round.batches || [];
  const latest = batches.at(-1);
  const earlier = batches.slice(0, -1).reverse();

  useEffect(() => () => {
    if (previewUrl) URL.revokeObjectURL(previewUrl);
  }, [previewUrl]);

  const upload = async (file) => {
    if (!file) return;
    const url = URL.createObjectURL(file);
    setPreviewUrl(url);
    setBusy(true);
    setErr(null);
    onAnnounce?.('Counting tilapia…');
    const fd = new FormData();
    fd.append('file', file);
    try {
      const r = await api.form(`/api/rounds/${round.id}/batch-photo`, fd);
      onRound(r.round);
      onAnnounce?.(r.batch.fish_count ? answerOf(r.batch) : (r.batch.reasons?.[0] || 'No fish found.'));
      if (!r.batch.fish_count) setErr(r.batch.reasons?.join(' ') || 'No fish found in that photo.');
    } catch (ex) {
      setErr(ex.message);
      onAnnounce?.(`Batch photo failed. ${ex.message}`);
    } finally {
      setBusy(false);
      setPreviewUrl((cur) => {
        if (cur) URL.revokeObjectURL(cur);
        return null;
      });
    }
  };

  const fromInput = async (e) => {
    const file = e.target.files?.[0];
    e.target.value = '';
    await upload(file);
  };

  const remove = async (batch) => {
    if (!window.confirm(`Delete group photo ${batch.n} and its ${batch.fish_count} fish?`)) return;
    setDeleting(batch.id);
    try {
      onRound(await api.del(`/api/rounds/${round.id}/batches/${batch.id}`));
    } catch (ex) {
      setErr(ex.message);
    } finally {
      setDeleting(null);
    }
  };

  const label = latest ? 'Take another batch photo' : 'Take batch photo';
  return (
    <section className="card batch-capture" aria-labelledby="batch-title">
      <h2 id="batch-title">Batch capture</h2>
      <p className="small muted">Lay the fish side by side on a plain surface, not touching, and photograph them all at once.
        Each tilapia is identified, counted, outlined and numbered. For visual lesion screening, use a Single fish round.</p>
      <label htmlFor={INPUT_ID} className={`btn primary batch-take ${busy ? 'is-busy' : ''}`} aria-disabled={busy || undefined}>
        <input id={INPUT_ID} className="sr-only" type="file" accept="image/*" capture="environment" onChange={fromInput}
          disabled={busy} />
        {busy ? <Loader2 size={18} className="spin" aria-hidden="true" /> : <Camera size={18} aria-hidden="true" />}
        {label}
      </label>
      {busy && (
        <div className="smart-pending" role="status">
          {previewUrl && <img className="smart-pending-thumb" src={previewUrl} alt="Uploading group photo" />}
          <span className="small muted"><Loader2 size={16} className="spin" aria-hidden="true" /> Counting tilapia…</span>
        </div>
      )}
      {err ? <Notice kind="error">{err}</Notice> : null}
      {latest ? (
        <BatchResult round={round} batch={latest} latest onDelete={remove} deleting={deleting === latest.id}
          onRound={onRound} onAnnounce={onAnnounce} />
      ) : null}
      {earlier.length ? (
        <Disclosure summary={`Earlier batch photos (${earlier.length})`} card={false}>
          <div className="stack">
            {earlier.map((b) => (
              <BatchResult key={b.id} round={round} batch={b} latest={false} onDelete={remove}
                deleting={deleting === b.id} onRound={onRound} onAnnounce={onAnnounce} />
            ))}
          </div>
        </Disclosure>
      ) : null}
    </section>
  );
}
