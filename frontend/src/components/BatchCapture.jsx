import { useEffect, useState } from 'react';
import { Camera, Fish, Loader2, Trash2 } from 'lucide-react';
import { Button, Disclosure, Notice } from './ui';
import { ApiImage } from './ApiMedia';
import { ClassBadge } from './Status';
import HandCount from './HandCount';
import { api } from '../lib/api';
import { formatBatchAnswer } from '../lib/batchPostProcess';

const INPUT_ID = 'batch-photo-input';

/** Fish of one batch photo, in photo order (#1, #2, …), from the round as stored. */
export function batchFish(round, batchId) {
  return round.fish
    .map((f) => ({ f, b: f.photos.find((p) => p.batch?.id === batchId)?.batch }))
    .filter((x) => x.b)
    .sort((x, y) => x.b.index - y.b.index);
}

export function answerOf(batch) {
  return formatBatchAnswer({
    ...batch,
    unscreened_count: batch.fish_count - batch.healthy_count - batch.flagged_count,
  });
}

export function BatchResult({
  round, batch, latest, onDelete, deleting, onDeleteFish, onRound, onAnnounce, onReroute, rerouting, readOnly = false,
}) {
  const fish = batchFish(round, batch.id);
  const totalMs = batch.inference_ms?.total;
  return (
    <div className="batch-result">
      <div className="row-between wrap gap-s">
        <p className={`batch-answer ${latest ? 'lg' : ''}`}>{answerOf(batch)}</p>
        {totalMs != null && <span className="xs subtle">{(totalMs / 1000).toFixed(2)} s</span>}
      </div>
      {batch.annotated_url ? (
        <ApiImage className="batch-photo" src={batch.annotated_url} alt={`Batch photo ${batch.n}: ${answerOf(batch)}`}
          loading="lazy" />
      ) : null}
      {batch.reasons?.length ? <p className="xs muted">{batch.reasons.join(' ')}</p> : null}
      <HandCount roundId={round.id} batch={batch} onRound={onRound} onAnnounce={onAnnounce} />
      {fish.length ? (
        <Disclosure summary={`Fish list (${fish.length})`} defaultOpen={latest} card={false} className="batch-list">
          <ol className="batch-fish">
            {fish.map(({ f, b }) => (
              <li key={f.id}>
                <span className="batch-num">#{b.index}</span>
                {b.seg_conf != null && (
                  <span className="xs subtle batch-seg-conf">{Math.round(b.seg_conf * 100)}% match</span>
                )}
                <ClassBadge cls={f.cls} conf={f.conf} />
                {b.rescued && <span className="tag">Rescued</span>}
                {!readOnly && onDeleteFish && (
                  <button
                    type="button"
                    className="btn ghost icon sm batch-fish-del"
                    aria-label={`Remove fish #${b.index}`}
                    onClick={() => onDeleteFish(f)}
                  >
                    <Trash2 size={15} aria-hidden="true" />
                  </button>
                )}
              </li>
            ))}
          </ol>
        </Disclosure>
      ) : null}
      {!readOnly && (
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

/**
 * Legacy batch photo mode: one photo of many tilapia. Every fish is counted, outlined, numbered and screened.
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
    onAnnounce?.('Counting and screening fish…');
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

  const removeFish = async (f) => {
    if (!window.confirm(`Remove fish ${f.code}?`)) return;
    try {
      await api.del(`/api/fish/${f.id}`);
      onRound(await api.get(`/api/rounds/${round.id}`));
    } catch (ex) {
      setErr(ex.message);
    }
  };

  const label = latest ? 'Take another batch photo' : 'Take batch photo';
  return (
    <section className="card batch-capture" aria-labelledby="batch-title">
      <h2 id="batch-title">Batch capture</h2>
      <p className="small muted">Lay the fish side by side on a plain surface, not touching, and photograph them all at once.
        Each fish is counted, outlined, numbered and screened for visible skin defects.</p>
      <label htmlFor={INPUT_ID} className={`btn primary batch-take ${busy ? 'is-busy' : ''}`} aria-disabled={busy || undefined}>
        <input id={INPUT_ID} className="sr-only" type="file" accept="image/*" capture="environment" onChange={fromInput}
          disabled={busy} />
        {busy ? <Loader2 size={18} className="spin" aria-hidden="true" /> : <Camera size={18} aria-hidden="true" />}
        {label}
      </label>
      {busy && (
        <div className="smart-pending" role="status">
          {previewUrl && <img className="smart-pending-thumb" src={previewUrl} alt="Uploading group photo" />}
          <span className="small muted"><Loader2 size={16} className="spin" aria-hidden="true" /> Counting and screening fish…</span>
        </div>
      )}
      {err ? <Notice kind="error">{err}</Notice> : null}
      {latest ? (
        <BatchResult round={round} batch={latest} latest onDelete={remove} deleting={deleting === latest.id}
          onDeleteFish={removeFish} onRound={onRound} onAnnounce={onAnnounce} />
      ) : null}
      {earlier.length ? (
        <Disclosure summary={`Earlier batch photos (${earlier.length})`} card={false}>
          <div className="stack">
            {earlier.map((b) => (
              <BatchResult key={b.id} round={round} batch={b} latest={false} onDelete={remove}
                deleting={deleting === b.id} onDeleteFish={removeFish} onRound={onRound} onAnnounce={onAnnounce} />
            ))}
          </div>
        </Disclosure>
      ) : null}
    </section>
  );
}
