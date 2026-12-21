import { useEffect, useState } from 'react';
import { Check } from 'lucide-react';
import { api } from '../lib/api';
import { formatCountDiff } from '../lib/counting';
import { Button } from './ui';

/**
 * Inline hand-count input for a batch photo (draft or completed round).
 * Saves on blur, Enter, or clicking Save and shows live System vs. Hand diff.
 */
export default function HandCount({ roundId, batch, onRound, onAnnounce }) {
  const saved = batch.hand_count ?? '';
  const [val, setVal] = useState(saved === '' ? '' : String(saved));
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState(null);
  const [justSaved, setJustSaved] = useState(false);

  useEffect(() => {
    setVal(batch.hand_count == null ? '' : String(batch.hand_count));
  }, [batch.hand_count, batch.id]);

  const systemCount = batch.system_count ?? batch.fish_count;
  const parsed = val === '' ? null : Number(val);
  const valid = parsed === null || (Number.isInteger(parsed) && parsed >= 0 && parsed <= 10000);
  const dirty = parsed !== (batch.hand_count ?? null);

  const save = async () => {
    if (!dirty) return;
    if (!valid) {
      setErr('Enter a whole number (0 or higher).');
      return;
    }
    setBusy(true);
    setErr(null);
    try {
      const res = await api.patch(`/api/rounds/${roundId}/batches/${batch.id}`, {
        hand_count: parsed,
        note: batch.note ?? null,
      });
      onRound?.(res.round);
      setJustSaved(true);
      setTimeout(() => setJustSaved(false), 1800);
      onAnnounce?.(
        parsed === null
          ? `Hand count cleared for batch photo ${batch.n}.`
          : `Hand count saved for batch photo ${batch.n}: ${formatCountDiff(systemCount, parsed)}.`,
      );
    } catch (ex) {
      setErr(ex.message);
    } finally {
      setBusy(false);
    }
  };

  const inputId = `hand-count-${batch.id}`;
  const summary = formatCountDiff(systemCount, valid ? parsed : batch.hand_count);

  return (
    <div className="hand-count">
      <div className="hand-count-row">
        <label htmlFor={inputId} className="hand-count-label">
          <span>Hand count</span>
          <input
            id={inputId}
            type="number"
            inputMode="numeric"
            min="0"
            max="10000"
            step="1"
            className="input hand-count-input"
            placeholder="Optional"
            value={val}
            disabled={busy}
            onChange={(e) => { setVal(e.target.value); setErr(null); }}
            onBlur={save}
            onKeyDown={(e) => { if (e.key === 'Enter') { e.preventDefault(); save(); } }}
          />
        </label>
        {dirty && (
          <Button type="button" className="sm primary" busy={busy} onClick={save}>
            Save
          </Button>
        )}
        {justSaved && !dirty && (
          <span className="xs tone-good hand-count-saved"><Check size={14} aria-hidden="true" /> Saved</span>
        )}
      </div>
      {summary && <p className="xs muted hand-count-diff">{summary}</p>}
      {err && <p className="xs tone-critical" role="alert">{err}</p>}
    </div>
  );
}
