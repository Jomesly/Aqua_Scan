import { useState } from 'react';
import { Link, useNavigate, useParams } from 'react-router-dom';
import {
  CheckCheck, ChevronLeft, Download, ImageOff, Plus, Trash2,
} from 'lucide-react';
import {
  ActionMenu, Button, Card, Disclosure, LoadError, Loading, ResponsiveList, ScanSteps, useToast,
} from '../components/ui';
import { useConfirm } from '../components/Motion';
import { ApiImage, ApiLink } from '../components/ApiMedia';
import { ClassBadge, DemoTag, HealthBadge } from '../components/Status';
import { RoundAssessment } from '../components/Assessment';
import AutoCapture from '../components/AutoCapture';
import FishCapture from '../components/FishCapture';
import BatchCapture, { BatchResults } from '../components/BatchCapture';
import { BATCH_SCREENING_NOTE, formatBatchAnswer } from '../lib/batchPostProcess';
import { api, useResource } from '../lib/api';
import { fmtDate, fmtNum, SIGNS_LABEL } from '../lib/format';
import { HEALTH_LABELS, NEEDS_ACTION, normalizeHealth } from '../lib/labels';

function isBatchFish(f, captureMode) {
  return captureMode === 'batch' || (f.photos || []).some((p) => Boolean(p.batch));
}

function Capture({ round, reload, setRound }) {
  const navigate = useNavigate();
  const toast = useToast();
  const confirm = useConfirm();
  const [busy, setBusy] = useState(null);
  const [announcement, setAnnouncement] = useState('');
  const replaceFish = (f) => setRound({ ...round, fish: round.fish.map((x) => (x.id === f.id ? f : x)) });

  const addFish = async () => {
    setBusy('add');
    try {
      const f = await api.post(`/api/rounds/${round.id}/fish`, {});
      setRound({ ...round, fish: [...round.fish, f] });
      setAnnouncement(`Fish ${f.code} added.`);
      setTimeout(() => document.getElementById(`fish-${f.id}`)?.scrollIntoView({ behavior: 'smooth', block: 'start' }), 50);
    } finally { setBusy(null); }
  };
  const removeFish = async (f) => {
    if (!(await confirm({
      title: `Remove fish ${f.code}?`, message: `Remove fish ${f.code} and its photos?`, confirmLabel: 'Remove fish', tone: 'danger',
    }))) return;
    await api.del(`/api/fish/${f.id}`);
    reload();
  };
  const autoMode = round.capture_mode === 'auto';
  const batchMode = round.capture_mode === 'batch';
  const singleFish = round.fish.filter((f) => !isBatchFish(f, round.capture_mode));
  const batchFishCount = round.fish.length - singleFish.length;
  const batches = round.batches || [];
  const hasAnyCaptured = round.fish.length > 0 || batches.length > 0;

  const complete = async () => {
    const missing = singleFish.filter((f) => !f.photos.some((p) => p.ok)).length;
    let msg;
    if (batchMode || (autoMode && singleFish.length === 0 && batchFishCount > 0)) {
      msg = `Complete this round? The count of ${formatBatchAnswer({ fish_count: round.fish.length })} will be saved and the round can no longer be edited.`;
    } else if (missing) {
      msg = `${missing} fish have no accepted photo and will count as not screened. Complete the round anyway?`;
    } else if (autoMode && batchFishCount > 0) {
      msg = `Complete this round? The screening statuses (${singleFish.length} single fish) and batch count (${formatBatchAnswer({ fish_count: batchFishCount })}) will be saved and the round can no longer be edited.`;
    } else {
      msg = 'Complete this round? The statuses will be saved and the round can no longer be edited.';
    }
    if (!(await confirm({ title: 'Save and finish this scan?', message: msg, confirmLabel: 'Save & finish', cancelLabel: 'Keep scanning' }))) return;
    setBusy('done');
    try {
      await api.post(`/api/rounds/${round.id}/complete`);
      toast('Round completed and saved');
      await reload();
    } finally { setBusy(null); }
  };
  const discard = async () => {
    if (!(await confirm({
      title: 'Discard this scan?', message: 'Delete this draft round and all its photos?', confirmLabel: 'Discard scan', tone: 'danger',
    }))) return;
    await api.del(`/api/rounds/${round.id}`);
    navigate(`/ponds/${round.pond_id}`);
  };
  const okCount = round.fish.filter((f) => f.photos.some((p) => p.ok)).length;

  return (
    <div className="stack capture">
      <ScanSteps current={1} />
      <p className="sr-only" role="status" aria-live="polite">{announcement}</p>

      {autoMode ? (
        <AutoCapture
          round={round}
          singleFish={singleFish}
          onRound={setRound}
          onAnnounce={setAnnouncement}
          renderSingleFish={(f, extra) => (
            <FishCapture
              key={f.id}
              fish={f}
              onChange={replaceFish}
              onDelete={() => removeFish(f)}
              onAnnounce={setAnnouncement}
              highlight={extra.highlight}
              plain
              onSwitchToBatch={extra.onSwitchToBatch}
              switchingToBatch={extra.switchingToBatch}
            />
          )}
        />
      ) : batchMode ? (
        <BatchCapture round={round} onRound={setRound} onAnnounce={setAnnouncement} />
      ) : (
        <>
          <Disclosure summary="Photo tips" defaultOpen={round.fish.length === 0}>
            <p className="small">For each fish: photograph <strong>Side A</strong> and <strong>Side B</strong>, filling most of the frame with the
              whole fish. Each photo is screened for visible skin defects (skin erosion, red sores). Weight, length and K come from the scale
              weight and ruler length you enter under Add weight &amp; length.</p>
          </Disclosure>

          {round.fish.length === 0 && <p className="muted">No fish yet. Add the first sampled fish.</p>}
          <div className="fish-list">
            {round.fish.map((f) => (
              <FishCapture key={f.id} fish={f} onChange={replaceFish} onDelete={() => removeFish(f)}
                onAnnounce={setAnnouncement} />
            ))}
          </div>
        </>
      )}
      {batchMode ? (
        <section className="card batch-summary" aria-label="Round tilapia count">
          <p className="batch-answer">Round total: {formatBatchAnswer({ fish_count: round.fish.length })}</p>
          <p className="small muted">{BATCH_SCREENING_NOTE}</p>
        </section>
      ) : autoMode ? (
        <>
          {batchFishCount > 0 && (
            <section className="card batch-summary" aria-label="Round tilapia count">
              <p className="batch-answer">Batch total: {formatBatchAnswer({ fish_count: batchFishCount })}</p>
              <p className="small muted">{BATCH_SCREENING_NOTE}</p>
            </section>
          )}
          {singleFish.length > 0 && (
            <Disclosure summary="Live preview of the round statuses">
              <RoundAssessment a={round.assessment} live />
            </Disclosure>
          )}
        </>
      ) : (
        <Disclosure summary="Live preview of the round statuses">
          <RoundAssessment a={round.assessment} live />
        </Disclosure>
      )}
      <div className={`sticky-actions capture-bar ${autoMode && !hasAnyCaptured ? 'is-idle' : ''}`}>
        {(batchMode || autoMode) ? null : <Button className="primary" icon={Plus} busy={busy === 'add'} onClick={addFish}>Add fish</Button>}
        <Button className={`finish-btn ${autoMode ? 'primary' : ''}`} icon={CheckCheck} busy={busy === 'done'} onClick={complete} disabled={!hasAnyCaptured}>
          <span>Save &amp; finish</span>
          {round.fish.length > 0 && <span className="count">{autoMode ? round.fish.length : `${okCount}/${round.fish.length}`}</span>}
        </Button>
        <ActionMenu label="More round actions" placement="up"
          items={[{ label: 'Discard draft round', icon: Trash2, danger: true, onClick: discard }]} />
      </div>
    </div>
  );
}

function TechAssessment({ round, onSaved }) {
  const [v, setV] = useState({ tech_health: round.tech_health || '', tech_readiness: round.tech_readiness || '' });
  const [busy, setBusy] = useState(false);
  const toast = useToast();
  const save = async () => {
    setBusy(true);
    try {
      await api.post(`/api/rounds/${round.id}/assessment`, v);
      toast('Pond check saved');
      onSaved();
    } finally { setBusy(false); }
  };
  return (
    <Disclosure summary="Your pond check (optional)" meta={round.tech_health || round.tech_readiness ? 'Recorded' : null}>
      <p className="subtle">
        Optional verified label for comparing against the system’s status in Results &amp; accuracy.
      </p>
      <div className="form-grid two">
        <label className="field"><span className="label-text">Pond health</span>
          <select className="select" value={v.tech_health} onChange={(e) => setV({ ...v, tech_health: e.target.value })}>
            <option value="">Not checked</option>
            {HEALTH_LABELS.map((x) => <option key={x}>{x}</option>)}
          </select></label>
        <label className="field"><span className="label-text">Harvest readiness</span>
          <select className="select" value={v.tech_readiness} onChange={(e) => setV({ ...v, tech_readiness: e.target.value })}>
            <option value="">Not checked</option>
            {['Not Ready', 'Approaching', 'Ready'].map((x) => <option key={x}>{x}</option>)}
          </select></label>
      </div>
      <div><Button className="primary" busy={busy} onClick={save}>Save pond check</Button></div>
    </Disclosure>
  );
}

function TechSigns({ fish, onSaved }) {
  const [busy, setBusy] = useState(false);
  const save = async (signs) => {
    if (!signs) return;
    setBusy(true);
    try { await api.post(`/api/fish/${fish.id}/review`, { signs, note: fish.tech_note }); onSaved(); } finally { setBusy(false); }
  };
  return (
    <select className="select sm" aria-label={`Your check of fish ${fish.code}`} disabled={busy}
      value={fish.tech_signs || ''} onChange={(e) => save(e.target.value)}>
      <option value="">Not checked</option>
      {Object.entries(SIGNS_LABEL).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
    </select>
  );
}

function FishPhotos({ f }) {
  return (
    <div className="row gap-s">
      {f.photos.length ? f.photos.map((p) => (
        <ApiLink key={p.id} className="thumb-link" href={p.annotated_url || p.url} target="_blank" rel="noreferrer"
          aria-label={`Open fish ${f.code} side ${p.side} photo`}>
          <ApiImage className="thumb" src={p.annotated_url || p.url} alt="" loading="lazy" />
        </ApiLink>
      )) : <span className="thumb-ph" title="No photos (demo data)"><ImageOff size={16} aria-hidden="true" /></span>}
    </div>
  );
}

function FishTable({ fish, reload }) {
  return (
    <div className="table-wrap">
      <table className="data">
        <thead>
          <tr><th>Fish</th><th>Photos</th><th>Screening</th><th>Status</th><th>Your check</th><th className="num">L cm</th>
            <th className="num">Est. g</th><th className="num">Scale g</th><th className="num">Ruler cm</th><th className="num">K</th></tr>
        </thead>
        <tbody>
          {fish.map((f) => (
            <tr key={f.id} className={normalizeHealth(f.status) === NEEDS_ACTION ? 'flagged' : ''}>
              <td><strong>{f.code}</strong>{f.source === 'demo' && <DemoTag />}</td>
              <td>
                <FishPhotos f={f} />
                {f.photos.length > 0 && <span className="xs subtle">{f.sides} of 2 photos</span>}
              </td>
              <td>{f.cls ? <ClassBadge cls={f.cls} conf={f.conf} /> : <span className="subtle">—</span>}</td>
              <td><HealthBadge value={f.status} /></td>
              <td className="small"><TechSigns fish={f} onSaved={reload} /></td>
              <td className="num">{fmtNum(f.length_cm)}</td>
              <td className="num">{fmtNum(f.est_weight_g, 0)}</td>
              <td className="num">{fmtNum(f.scale_weight_g, 0)}</td>
              <td className="num">{fmtNum(f.ruler_length_cm)}</td>
              <td className="num">{fmtNum(f.k, 2)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function FishRow({ f, reload }) {
  return (
    <div className={`fish-row ${normalizeHealth(f.status) === NEEDS_ACTION ? 'flagged' : ''}`}>
      <div className="fish-row-head">
        <strong>{f.code}</strong>
        <HealthBadge value={f.status} />
        {f.source === 'demo' && <DemoTag />}
      </div>
      <TechSigns fish={f} onSaved={reload} />
      <details className="fish-row-more">
        <summary>Photos and measurements</summary>
        <div className="fish-row-body">
          <FishPhotos f={f} />
          {f.cls && <ClassBadge cls={f.cls} conf={f.conf} />}
          <dl className="measure">
            <div><dt>Length</dt><dd>{f.length_cm != null ? `${fmtNum(f.length_cm)} cm` : '—'}</dd></div>
            <div><dt>Est. weight</dt><dd>{f.est_weight_g != null ? `${fmtNum(f.est_weight_g, 0)} g` : '—'}</dd></div>
            <div><dt>Scale</dt><dd>{f.scale_weight_g != null ? `${fmtNum(f.scale_weight_g, 0)} g` : '—'}</dd></div>
            <div><dt>Ruler</dt><dd>{f.ruler_length_cm != null ? `${fmtNum(f.ruler_length_cm)} cm` : '—'}</dd></div>
            <div><dt>K</dt><dd>{fmtNum(f.k, 2)}</dd></div>
          </dl>
        </div>
      </details>
    </div>
  );
}

function Results({ round, reload, onRound }) {
  const [announcement, setAnnouncement] = useState('');
  const live = <p className="sr-only" role="status" aria-live="polite">{announcement}</p>;
  if (round.capture_mode === 'batch') {
    // Count-only round: tilapia count and photos, no health verdict (v1.1.0 batch rounds included).
    return (
      <div className="stack">
        {live}
        <BatchResults round={round} onRound={onRound} onAnnounce={setAnnouncement} />
      </div>
    );
  }
  const singleFish = round.fish.filter((f) => !isBatchFish(f, round.capture_mode));
  const hasBatches = (round.batches || []).length > 0;
  if (round.capture_mode === 'auto') {
    if (singleFish.length === 0 && hasBatches) {
      return (
        <div className="stack">
          {live}
          <BatchResults round={round} onRound={onRound} onAnnounce={setAnnouncement} />
        </div>
      );
    }
    return (
      <div className="stack">
        <RoundAssessment a={round.assessment} />
        {live}
        {hasBatches && <BatchResults round={round} onRound={onRound} onAnnounce={setAnnouncement} />}
        <Card
          title="Sampled fish"
          flush
          hint="Screening flags visible defects only. It does not name a disease and is not a diagnosis. Optionally record your check of any fish to compare against the system in Results & accuracy."
        >
          <ResponsiveList
            label="Sampled fish"
            items={singleFish}
            getKey={(f) => f.id}
            renderTable={() => <FishTable fish={singleFish} reload={reload} />}
            renderCard={(f) => <FishRow f={f} reload={reload} />}
            empty={<p className="card-pad muted">No single-fish photos in this round.</p>}
          />
        </Card>
        {singleFish.length > 0 && <TechAssessment round={round} onSaved={reload} />}
      </div>
    );
  }
  return (
    <div className="stack">
      <RoundAssessment a={round.assessment} />
      <Card
        title="Sampled fish"
        flush
        hint="Screening flags visible defects only. It does not name a disease and is not a diagnosis. Optionally record your check of any fish to compare against the system in Results & accuracy."
      >
        <ResponsiveList
          label="Sampled fish"
          items={round.fish}
          getKey={(f) => f.id}
          renderTable={() => <FishTable fish={round.fish} reload={reload} />}
          renderCard={(f) => <FishRow f={f} reload={reload} />}
          empty={<p className="card-pad muted">No fish in this round.</p>}
        />
      </Card>
      <TechAssessment round={round} onSaved={reload} />
    </div>
  );
}

export default function Round() {
  const { roundId } = useParams();
  const { data, error, loading, reload } = useResource(`/api/rounds/${roundId}`, { deps: [roundId] });
  const [local, setLocal] = useState(null);
  if (loading && !data) return <Loading />;
  if (error && !data) return <LoadError error={error} onRetry={reload} />;
  const round = local && local.id === data.id && local.status === data.status ? local : data;
  const doReload = async () => { setLocal(null); await reload(); };
  const setRound = (r) => setLocal(r);
  const editing = round.status === 'draft';

  const singleCount = round.fish.filter((f) => !isBatchFish(f, round.capture_mode)).length;
  const batchCount = round.fish.length - singleCount;
  let countSummary;
  if (round.capture_mode === 'batch') {
    countSummary = `Batch photo · ${formatBatchAnswer({ fish_count: round.fish.length })}`;
  } else if (round.capture_mode === 'auto' && batchCount > 0 && singleCount > 0) {
    countSummary = `${singleCount} single fish · ${formatBatchAnswer({ fish_count: batchCount })}`;
  } else if (round.capture_mode === 'auto' && batchCount > 0) {
    countSummary = formatBatchAnswer({ fish_count: batchCount });
  } else {
    countSummary = `${round.fish.length} fish`;
  }

  return (
    <div className="stack">
      <Link to={`/ponds/${round.pond_id}`} className="back-link"><ChevronLeft size={18} aria-hidden="true" />{round.pond_name}</Link>
      <div className="page-head row-between wrap">
        <div>
          <span className="eyebrow">
            Scan · {round.status === 'draft' ? 'In progress' : 'Saved'}
            {round.source === 'demo' && <DemoTag />}
          </span>
          <h1>{round.pond_name}, {fmtDate(round.sampled_at)}</h1>
          <p>{round.days_of_culture != null ? `Day ${fmtNum(round.days_of_culture, 0)} since stocking · ` : ''}{countSummary}
            {round.capture_condition ? ` · ${round.capture_condition}` : ''}{round.created_by ? ` · by ${round.created_by}` : ''}</p>
        </div>
        {!editing && (
          <div className="page-actions">
            <ApiLink
              className="btn"
              href={`/api/export/fish.csv?round_id=${round.id}`}
              download={`tilapiers-round-${round.id}.csv`}
            >
              <Download size={18} aria-hidden="true" />Export this round (CSV)
            </ApiLink>
          </div>
        )}
      </div>
      {editing
        ? <Capture round={round} reload={doReload} setRound={(r) => { setRound(r); api.get(`/api/rounds/${round.id}`).then(setLocal); }} />
        : <Results round={round} reload={doReload} onRound={setRound} />}
    </div>
  );
}
