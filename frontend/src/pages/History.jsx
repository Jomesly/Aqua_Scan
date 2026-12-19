import { useCallback, useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { Camera, ChevronRight, Clock } from 'lucide-react';
import { Button, Card, Empty, LoadError, Loading, ResponsiveList, Segmented } from '../components/ui';
import { DemoTag, HealthBadge, ReadinessBadge } from '../components/Status';
import { api } from '../lib/api';
import { captureModeLabel } from '../lib/counting';
import { fmtDate } from '../lib/format';

const PAGE_SIZE = 50;

export default function History() {
  const [status, setStatus] = useState('all');
  const [items, setItems] = useState([]);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(true);
  const [loadingMore, setLoadingMore] = useState(false);
  const [error, setError] = useState(null);

  const load = useCallback(async (offset = 0, append = false) => {
    if (append) setLoadingMore(true);
    else setLoading(true);
    setError(null);
    const qs = new URLSearchParams({ limit: String(PAGE_SIZE), offset: String(offset) });
    if (status !== 'all') qs.set('status', status);
    try {
      const data = await api.get(`/api/rounds?${qs.toString()}`);
      setItems((prev) => (append ? [...prev, ...data.items] : data.items));
      setTotal(data.total);
    } catch (ex) {
      setError(ex);
    } finally {
      setLoading(false);
      setLoadingMore(false);
    }
  }, [status]);

  useEffect(() => {
    load(0, false);
  }, [load]);

  const hasMore = items.length < total;

  return (
    <div className="stack">
      <div className="page-head row-between wrap">
        <div>
          <span className="eyebrow">History</span>
          <h1>Sampling rounds</h1>
          <p>Past and in-progress sampling rounds across all ponds, newest first.</p>
        </div>
        <div className="page-actions">
          <Link className="btn primary" to="/sample"><Camera size={18} aria-hidden="true" />Start scan</Link>
        </div>
      </div>

      <div className="row-between wrap gap-s">
        <Segmented
          name="history-status"
          label="Filter rounds by status"
          value={status}
          onChange={setStatus}
          options={[
            { value: 'all', label: 'All' },
            { value: 'completed', label: 'Completed' },
            { value: 'draft', label: 'Drafts' },
          ]}
        />
        {!loading && <span className="xs muted">{total} {total === 1 ? 'round' : 'rounds'}</span>}
      </div>

      {loading ? <Loading /> : error ? <LoadError error={error} onRetry={() => load(0, false)} /> : (
        <Card flush>
          <ResponsiveList
            label="Sampling round history"
            items={items}
            getKey={(r) => r.id}
            empty={(
              <Empty
                icon={Clock}
                title="No sampling rounds yet"
                action={<Link className="btn primary" to="/sample">Start a scan</Link>}
              >
                Completed and draft sampling rounds will appear here.
              </Empty>
            )}
            renderTable={() => (
              <div className="table-wrap">
                <table className="data">
                  <thead>
                    <tr>
                      <th>Date</th>
                      <th>Pond</th>
                      <th>Status</th>
                      <th>Mode</th>
                      <th className="num">Fish</th>
                      <th className="num">Groups</th>
                      <th>Health</th>
                      <th>Readiness</th>
                    </tr>
                  </thead>
                  <tbody>
                    {items.map((r) => (
                      <tr key={r.id}>
                        <td>
                          <Link to={`/rounds/${r.id}`}>{fmtDate(r.sampled_at)}</Link>
                          {r.source === 'demo' && <DemoTag />}
                        </td>
                        <td><Link to={`/ponds/${r.pond_id}`}>{r.pond_name}</Link></td>
                        <td>
                          <span className={`tag ${r.status === 'draft' ? 'warn' : 'good'}`}>
                            {r.status === 'draft' ? 'Draft' : 'Completed'}
                          </span>
                        </td>
                        <td className="small">{captureModeLabel(r.capture_mode)}</td>
                        <td className="num">{r.n_fish}</td>
                        <td className="num">{r.n_batches || '—'}</td>
                        <td>{r.status === 'draft' ? <span className="subtle">In progress</span> : <HealthBadge value={r.health} />}</td>
                        <td>{r.status === 'draft' ? <span className="subtle">In progress</span> : <ReadinessBadge value={r.readiness} />}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
            renderCard={(r) => (
              <Link to={`/rounds/${r.id}`} className="round-row">
                <span className="round-row-top">
                  <strong>{r.pond_name}</strong>
                  <span className="subtle">{fmtDate(r.sampled_at)} · {r.n_fish} fish{r.n_batches ? ` · ${r.n_batches} group${r.n_batches === 1 ? '' : 's'}` : ''}</span>
                  <span className={`tag ${r.status === 'draft' ? 'warn' : ''}`}>
                    {r.status === 'draft' ? 'Draft' : captureModeLabel(r.capture_mode)}
                  </span>
                  {r.source === 'demo' && <DemoTag />}
                </span>
                <span className="round-row-badges">
                  {r.status === 'draft'
                    ? <span className="subtle small">In progress</span>
                    : <><HealthBadge value={r.health} /><ReadinessBadge value={r.readiness} /></>}
                </span>
                <ChevronRight size={18} aria-hidden="true" className="round-row-chev" />
              </Link>
            )}
          />
        </Card>
      )}

      {hasMore && (
        <div className="row" style={{ justifyContent: 'center' }}>
          <Button type="button" busy={loadingMore} onClick={() => load(items.length, true)}>
            Load more ({items.length} of {total})
          </Button>
        </div>
      )}
    </div>
  );
}
