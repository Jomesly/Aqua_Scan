import { useEffect, useRef, useState } from 'react';
import { Camera, Images, Loader2, RotateCcw, Sparkles } from 'lucide-react';
import { Button, Notice } from './ui';
import FishCapture from './FishCapture';
import { BatchResult, answerOf } from './BatchCapture';
import { api } from '../lib/api';

const CAM_INPUT_ID = 'smart-camera-input';
const GALLERY_INPUT_ID = 'smart-gallery-input';

/**
 * Smart Auto-Detect Capture for `capture_mode === 'auto'` draft rounds.
 * Operator takes or chooses a photo; the server automatically routes 0 -> tips,
 * 1 -> single fish (+ Side B prompt), 2+ -> group photo (+ outlines, count, hand count).
 */
export default function SmartCapture({ round, onRound, onAnnounce }) {
  const [queue, setQueue] = useState([]); // [{ id, name, previewUrl }]
  const [busy, setBusy] = useState(false);
  const [deletingBatch, setDeletingBatch] = useState(null);
  const [reroutingId, setReroutingId] = useState(null);
  const [noneState, setNoneState] = useState(null); // { file, reasons, tips }
  const [err, setErr] = useState(null);
  const cameraRef = useRef(null);
  const previewUrlsRef = useRef(new Set());

  useEffect(() => {
    const urls = previewUrlsRef.current;
    return () => {
      urls.forEach((u) => URL.revokeObjectURL(u));
      urls.clear();
    };
  }, []);

  const uploadSingleFile = async (file, forceMode = 'auto') => {
    const previewUrl = URL.createObjectURL(file);
    previewUrlsRef.current.add(previewUrl);
    const itemId = `${Date.now()}-${Math.random().toString(36).slice(2, 7)}`;
    setQueue((q) => [...q, { id: itemId, name: file.name || 'photo', previewUrl }]);
    setErr(null);
    onAnnounce?.(forceMode === 'single' ? 'Screening photo as one fish…' : 'Counting and screening fish…');

    const fd = new FormData();
    fd.append('file', file);
    if (forceMode !== 'auto') fd.append('force_mode', forceMode);
    try {
      const res = await api.form(`/api/rounds/${round.id}/capture`, fd);
      onRound(res.round);
      if (res.detected_mode === 'none') {
        setNoneState({ file, reasons: res.reasons || [], tips: res.tips || [] });
        onAnnounce?.('No tilapia detected. Check the photo quality tips and retake.');
      } else if (res.detected_mode === 'single') {
        setNoneState(null);
        const f = res.fish;
        onAnnounce?.(`1 fish detected (${f?.code || 'fish'}). Add Side B photo to screen the other side.`);
        if (f?.id) {
          setTimeout(() => {
            const el = document.getElementById(`fish-${f.id}`);
            el?.scrollIntoView({ behavior: 'smooth', block: 'start' });
          }, 60);
        }
      } else if (res.detected_mode === 'batch') {
        setNoneState(null);
        onAnnounce?.(`Group photo detected: ${answerOf(res.batch)}`);
      }
    } catch (ex) {
      setErr(ex.message);
      onAnnounce?.(`Photo upload failed. ${ex.message}`);
    } finally {
      setQueue((q) => q.filter((x) => x.id !== itemId));
      URL.revokeObjectURL(previewUrl);
      previewUrlsRef.current.delete(previewUrl);
    }
  };

  const processFiles = async (fileList) => {
    const files = Array.from(fileList || []).filter(Boolean);
    if (!files.length) return;
    setBusy(true);
    try {
      // Sequential upload prevents overwhelming CPU inference on multi-file gallery picks.
      for (const file of files) {
        await uploadSingleFile(file, 'auto');
      }
    } finally {
      setBusy(false);
    }
  };

  const onFileInput = async (e) => {
    const files = e.target.files ? Array.from(e.target.files) : [];
    e.target.value = '';
    await processFiles(files);
  };

  const treatNoneAsSingle = async () => {
    if (!noneState?.file || busy) return;
    setBusy(true);
    try {
      await uploadSingleFile(noneState.file, 'single');
    } finally {
      setBusy(false);
    }
  };

  const handleReroute = async (captureId, targetMode) => {
    setReroutingId(captureId);
    setErr(null);
    onAnnounce?.(targetMode === 'batch' ? 'Switching photo to group mode…' : 'Switching photo to single-fish mode…');
    try {
      const res = await api.post(`/api/rounds/${round.id}/capture/${captureId}/reroute`, { mode: targetMode });
      onRound(res.round);
      if (res.detected_mode === 'single') {
        onAnnounce?.(`Switched to single fish (${res.fish?.code || ''}). Add Side B photo if needed.`);
      } else if (res.detected_mode === 'batch') {
        onAnnounce?.(`Switched to group photo: ${answerOf(res.batch)}`);
      }
    } catch (ex) {
      setErr(ex.message);
      onAnnounce?.(`Could not switch mode. ${ex.message}`);
    } finally {
      setReroutingId(null);
    }
  };

  const replaceFish = (updatedFish) => {
    onRound({ ...round, fish: round.fish.map((x) => (x.id === updatedFish.id ? updatedFish : x)) });
  };

  const removeSingleFish = async (f) => {
    if (!window.confirm(`Remove fish ${f.code} and its photos?`)) return;
    try {
      await api.del(`/api/fish/${f.id}`);
      onRound(await api.get(`/api/rounds/${round.id}`));
    } catch (ex) {
      setErr(ex.message);
    }
  };

  const removeBatch = async (batch) => {
    if (!window.confirm(`Delete group photo ${batch.n} and its ${batch.fish_count} fish?`)) return;
    setDeletingBatch(batch.id);
    try {
      onRound(await api.del(`/api/rounds/${round.id}/batches/${batch.id}`));
    } catch (ex) {
      setErr(ex.message);
    } finally {
      setDeletingBatch(null);
    }
  };

  const removeBatchFish = async (f) => {
    if (!window.confirm(`Remove fish ${f.code}?`)) return;
    try {
      await api.del(`/api/fish/${f.id}`);
      onRound(await api.get(`/api/rounds/${round.id}`));
    } catch (ex) {
      setErr(ex.message);
    }
  };

  const singleFish = (round.fish || []).filter((f) => !f.photos.some((p) => p.batch));
  const batches = [...(round.batches || [])].reverse(); // newest first

  return (
    <div className="stack smart-capture">
      <section className="card smart-capture-card" aria-labelledby="smart-capture-title">
        <div className="row-between wrap gap-s">
          <h2 id="smart-capture-title">Photograph fish</h2>
          <span className="tag smart-auto-badge">
            <Sparkles size={14} aria-hidden="true" />
            Auto-detect (single fish or group photo)
          </span>
        </div>
        <p className="small muted">
          Take or choose a photo of <strong>one fish</strong> or a <strong>group of fish</strong>. Tilapiers
          automatically checks for skin defects on a single fish (prompting for Side B) or outlines, numbers, and
          counts every fish in a group photo.
        </p>
        <div className="row wrap gap-s smart-actions">
          <label
            htmlFor={CAM_INPUT_ID}
            className={`btn primary smart-take ${busy ? 'is-busy' : ''}`}
            aria-disabled={busy || undefined}
          >
            <input
              ref={cameraRef}
              id={CAM_INPUT_ID}
              className="sr-only"
              type="file"
              accept="image/*"
              capture="environment"
              onChange={onFileInput}
              disabled={busy}
            />
            {busy ? <Loader2 size={18} className="spin" aria-hidden="true" /> : <Camera size={18} aria-hidden="true" />}
            Take photo
          </label>
          <label
            htmlFor={GALLERY_INPUT_ID}
            className={`btn smart-gallery ${busy ? 'is-busy' : ''}`}
            aria-disabled={busy || undefined}
          >
            <input
              id={GALLERY_INPUT_ID}
              className="sr-only"
              type="file"
              accept="image/*"
              multiple
              onChange={onFileInput}
              disabled={busy}
            />
            <Images size={18} aria-hidden="true" />
            Choose from gallery
          </label>
        </div>

        {queue.length > 0 && (
          <div className="stack" role="status">
            {queue.map((item) => (
              <div key={item.id} className="smart-pending">
                <img className="smart-pending-thumb" src={item.previewUrl} alt={`Uploading ${item.name}`} />
                <div className="smart-pending-meta">
                  <span className="small"><Loader2 size={16} className="spin" aria-hidden="true" /> Counting and screening fish…</span>
                  <span className="xs muted">{item.name}</span>
                </div>
              </div>
            ))}
          </div>
        )}

        {err && <Notice kind="error">{err}</Notice>}

        {noneState && (
          <Notice kind="warn">
            <strong>No fish detected in that photo.</strong> Nothing was saved.
            {noneState.tips?.length > 0 && (
              <ul className="reasons">
                {noneState.tips.map((tip) => <li key={tip}>{tip}</li>)}
              </ul>
            )}
            <div className="row wrap gap-s" style={{ marginTop: 10 }}>
              <Button type="button" className="sm primary" icon={RotateCcw} onClick={() => cameraRef.current?.click()} disabled={busy}>
                Retake
              </Button>
              <Button type="button" className="sm" onClick={treatNoneAsSingle} busy={busy}>
                Treat as one fish anyway
              </Button>
            </div>
          </Notice>
        )}
      </section>

      {singleFish.length > 0 && (
        <section className="stack" aria-labelledby="single-fish-h">
          <h2 className="section-label" id="single-fish-h">Single fish ({singleFish.length})</h2>
          <div className="fish-list">
            {singleFish.map((f) => (
              <FishCapture
                key={f.id}
                fish={f}
                showSideBPrompt
                onChange={replaceFish}
                onDelete={() => removeSingleFish(f)}
                onAnnounce={onAnnounce}
                onReroute={handleReroute}
                rerouting={reroutingId === f.photos.find((p) => p.side === 'A')?.capture?.id}
              />
            ))}
          </div>
        </section>
      )}

      {batches.length > 0 && (
        <section className="stack" aria-labelledby="group-photos-h">
          <h2 className="section-label" id="group-photos-h">Group photos ({batches.length})</h2>
          {batches.map((b, i) => (
            <div key={b.id} className="card">
              <BatchResult
                round={round}
                batch={b}
                latest={i === 0}
                onDelete={removeBatch}
                deleting={deletingBatch === b.id}
                onDeleteFish={removeBatchFish}
                onRound={onRound}
                onAnnounce={onAnnounce}
                onReroute={handleReroute}
                rerouting={reroutingId === b.id}
              />
            </div>
          ))}
        </section>
      )}

      {singleFish.length === 0 && batches.length === 0 && !busy && !noneState && (
        <p className="muted small">No photos yet. Take or choose a photo above to start screening.</p>
      )}
    </div>
  );
}
