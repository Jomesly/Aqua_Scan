import { Link } from 'react-router-dom';
import { ArrowRight, Camera, ChevronRight, Clock, Fish, PencilLine } from 'lucide-react';
import { Card, Empty, LoadError, Loading, Notice } from '../components/ui';
import { DemoTag, HealthBadge, ProvisionalTag, ReadinessBadge } from '../components/Status';
import { useResource } from '../lib/api';
import { useAuth } from '../lib/auth';
import { captureModeLabel } from '../lib/counting';
import { fmtDate, fmtNum } from '../lib/format';
import { NEEDS_ACTION, normalizeHealth } from '../lib/labels';

function PondCard({ item }) {
  const { pond, latest, drafts } = item;
  const health = normalizeHealth(latest?.health);
  const tone = health === NEEDS_ACTION ? 'crit' : health === 'Watch' ? 'attn' : '';
  return (
    <article className={`card pond-card ${tone}`}>
      <div className="pond-card-head">
        <div>
          <h2><Link to={`/ponds/${pond.id}`} className="stretched">{pond.name}</Link></h2>
          <p className="subtle">
            {latest ? `Last round ${fmtDate(latest.sampled_at)}` : 'No completed round yet'}
            {latest?.avg_weight_g != null ? ` · ${fmtNum(latest.avg_weight_g, 0)}\u00A0g avg` : ''}
          </p>
        </div>
        {pond.source === 'demo' && <DemoTag />}
      </div>
      {latest && (
        <div className="status-pair">
          <div><span className="k">Health</span><HealthBadge value={latest.health} /></div>
          <div><span className="k">Harvest readiness</span><ReadinessBadge value={latest.readiness} /></div>
        </div>
      )}
      {drafts.length > 0 && (
        <Link className="btn sm draft-link" to={`/rounds/${drafts[0]}`}>
          <PencilLine size={16} aria-hidden="true" /> Resume draft round
        </Link>
      )}
      <ChevronRight className="pond-card-chev" size={20} aria-hidden="true" />
    </article>
  );
}

/** Farm summary open by default so key farm figures are immediately visible on Home. */
function FarmSummary({ data }) {
  const latest = data.ponds.map((p) => p.latest).filter(Boolean);
  const biomass = latest.reduce((sum, l) => sum + (l.biomass_kg || 0), 0);
  const ready = latest.filter((l) => l.readiness === 'Ready').length;
  const flagged = latest.filter((l) => ['Watch', NEEDS_ACTION].includes(normalizeHealth(l.health))).length;
  const n = data.ponds.length;
  const provisional = !data.thresholds_confirmed;
  const parts = [
    `${n} ${n === 1 ? 'pond' : 'ponds'}`,
    flagged ? `${flagged} ${flagged === 1 ? 'needs' : 'need'} attention` : 'all normal',
    latest.length ? `${fmtNum(biomass, 0)} kg standing` : null,
  ].filter(Boolean);
  return (
    <details className={`farm-summary ${flagged ? 'attn' : ''}`} open>
      <summary>
        <ChevronRight size={18} aria-hidden="true" />
        <span className="farm-summary-line">{parts.join(' · ')}</span>
        {provisional && <span className="farm-summary-flag"><ProvisionalTag /></span>}
      </summary>
      <dl className="farm-figs">
        <div><dt>Ponds monitored</dt><dd>{n}</dd><dd className="foot">{latest.length} with a completed round</dd></div>
        <div><dt>Standing biomass</dt><dd>{fmtNum(biomass, 0)}<small>kg</small></dd><dd className="foot">Sum of latest estimates</dd></div>
        <div className={ready ? 'good' : ''}><dt>Ready to harvest</dt><dd>{ready}<small>of {n}</small></dd><dd className="foot">All readiness indicators met</dd></div>
        <div className={flagged ? 'crit' : ''}><dt>Needing attention</dt><dd>{flagged}</dd><dd className="foot">{flagged ? 'Watch or Needs action' : 'All monitored ponds normal'}</dd></div>
      </dl>
      {provisional && (
        <p className="subtle farm-prov">
          {!data.thresholds_confirmed && <>Status cutoffs are <strong>provisional</strong> until confirmed with BFAR. </>}
          <Link to="/settings?tab=cutoffs" className="inline-link">Review in Settings</Link>
        </p>
      )}
    </details>
  );
}

function CurrentRoundCard({ round }) {
  if (!round) return null;
  return (
    <section className="card current-round" aria-labelledby="current-round-h">
      <div className="row-between wrap gap-s">
        <div>
          <span className="eyebrow">Current sampling round · Draft</span>
          <h2 id="current-round-h">{round.pond_name}</h2>
          <p className="subtle">
            {fmtDate(round.sampled_at)} · {round.n_fish} {round.n_fish === 1 ? 'fish' : 'fish'}
            {round.n_batches ? ` · ${round.n_batches} group ${round.n_batches === 1 ? 'photo' : 'photos'}` : ''}
            {` · ${captureModeLabel(round.capture_mode)}`}
          </p>
        </div>
        <Link className="btn primary" to={`/rounds/${round.id}`}>
          <PencilLine size={18} aria-hidden="true" />Continue round
        </Link>
      </div>
    </section>
  );
}

function RecentRounds({ rounds }) {
  if (!rounds?.length) return null;
  return (
    <Card
      title="Recent sampling rounds"
      icon={Clock}
      flush
      actions={(
        <Link className="btn ghost sm" to="/history">
          View all history <ArrowRight size={15} aria-hidden="true" />
        </Link>
      )}
    >
      <ul className="rlist recent-rounds" aria-label="Recent sampling rounds">
        {rounds.map((r) => (
          <li key={r.id} className="rlist-item">
            <Link to={`/rounds/${r.id}`} className="round-row">
              <span className="round-row-top">
                <strong>{r.pond_name}</strong>
                <span className="subtle">
                  {fmtDate(r.sampled_at)} · {r.n_fish} fish
                  {r.n_batches ? ` · ${r.n_batches} group${r.n_batches === 1 ? '' : 's'}` : ''}
                </span>
                {r.status === 'draft' && <span className="tag warn">Draft</span>}
                {r.source === 'demo' && <DemoTag />}
              </span>
              <span className="round-row-badges">
                {r.status === 'draft'
                  ? <span className="subtle small">In progress</span>
                  : <HealthBadge value={r.health} />}
              </span>
              <ChevronRight size={18} aria-hidden="true" className="round-row-chev" />
            </Link>
          </li>
        ))}
      </ul>
    </Card>
  );
}

export default function Dashboard() {
  const { user } = useAuth();
  const { data, error, loading, reload } = useResource('/api/dashboard', { interval: 30000 });
  if (loading && !data) return <Loading />;
  if (error && !data) return <LoadError error={error} onRetry={reload} />;
  const hour = new Date().getHours();
  const greet = hour < 12 ? 'Good morning' : hour < 18 ? 'Good afternoon' : 'Good evening';
  const hasPonds = data.ponds.length > 0;

  return (
    <div className="stack">
      <div className="page-head home-head">
        <h1>{greet}, {user.full_name.split(' ')[0]}</h1>
        {hasPonds && (
          <Link className="btn primary" to="/sample"><Camera size={18} aria-hidden="true" />Start scan</Link>
        )}
      </div>

      {hasPonds && <FarmSummary data={data} />}

      <CurrentRoundCard round={data.current_round} />

      {!data.screener?.available && (
        <Notice kind="error"><strong>Screening model unavailable.</strong> {data.screener?.error} Fish will be marked “Not screened”.</Notice>
      )}

      {!hasPonds ? (
        <Empty
          icon={Fish}
          title="No ponds yet"
          action={<Link className="btn primary" to="/ponds">Add your first pond</Link>}
        >
          Add a pond with its stocking details to start scanning fish.
        </Empty>
      ) : (
        <>
          <section aria-labelledby="ponds-h" className="stack">
            <h2 className="section-label" id="ponds-h">Ponds</h2>
            <div className="pond-grid">
              {data.ponds.map((p) => <PondCard key={p.pond.id} item={p} />)}
            </div>
          </section>
          <RecentRounds rounds={data.recent_rounds} />
        </>
      )}
    </div>
  );
}
