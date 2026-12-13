import { useEffect, useState } from 'react';
import { Link, Navigate, NavLink, Outlet, useLocation } from 'react-router-dom';
import {
  BookOpen, Camera, CircleHelp, ClipboardCheck, FlaskConical, Info, LayoutDashboard, LogOut, Moon,
  Plus, Stethoscope, Sun, UserRound, Wrench,
} from 'lucide-react';
import { useResource } from '../lib/api';
import { can, ROLE_LABEL, useAuth } from '../lib/auth';
import { Loading } from './ui';

/** Brand mark: a Nile tilapia (spiny back fin, barred tail) inside a gold ring that fills toward harvest size. */
export function FishMark({ size = 34 }) {
  const cut = 'var(--mark-cut, #0b4f4a)';
  return (
    <svg className="fish-mark" width={size} height={size} viewBox="0 0 48 48" aria-hidden="true" fill="none">
      <circle cx="24" cy="24" r="21" stroke="currentColor" strokeWidth="2.4" opacity=".2" />
      <circle cx="24" cy="24" r="21" stroke="#f2b84b" strokeWidth="2.4" strokeLinecap="round"
        pathLength="100" strokeDasharray="68 100" transform="rotate(118 24 24)" />
      <g transform="translate(23.6 24) scale(.9) translate(-24.6 -24.6)">
        <path fill="currentColor" d="M13.2 18.1l1.2-2.5 1.2 1.6 1.4-2.6 1.3 1.9 1.5-2.4 1.4 2.1 1.5-2 1.3 2.1c3.6-.7 7.2.9 9 4.1z" />
        <path fill="currentColor" d="M23 31.2l3.4 3.4c2.2-1 4-2.8 4.8-5.4z" />
        <path fill="currentColor" d="M7 24.6c.8-4.5 5.6-7.6 11.8-7.8 6.2-.2 11.4 2 14.4 5.2l.4 2.4-.4 2.4c-3 3.2-8 5-14 5-6.6 0-11.4-2.8-12.2-7.2z" />
        <path fill="currentColor" d="M32.8 21.6c2.4-1.6 5.8-2.4 8-2 1 1.6 1.4 3.2 1.4 4.8s-.4 3.2-1.4 4.8c-2.2.4-5.6-.4-8-2z" />
        <path d="M36 21v6.8M38.6 20.2v8.4" stroke={cut} strokeWidth="1.1" strokeLinecap="round" opacity=".5" />
        <path d="M14.6 19.4c-1.4 3-1.4 7.2 0 10.2" stroke={cut} strokeWidth="1.3" strokeLinecap="round" opacity=".5" />
        <circle cx="10.6" cy="23.3" r="1.7" fill="#f2b84b" />
        <circle cx="10.3" cy="23.1" r=".7" fill={cut} />
      </g>
    </svg>
  );
}

export function ThemeToggle() {
  const [theme, setTheme] = useState(() => document.documentElement.getAttribute('data-theme') || 'light');
  useEffect(() => {
    document.documentElement.setAttribute('data-theme', theme);
    try { localStorage.setItem('theme', theme); } catch { /* private mode */ }
  }, [theme]);
  const next = theme === 'dark' ? 'light' : 'dark';
  return (
    <button type="button" className="btn ghost icon" onClick={() => setTheme(next)} aria-label={`Switch to ${next} theme`}>
      {theme === 'dark' ? <Sun size={20} aria-hidden="true" /> : <Moon size={20} aria-hidden="true" />}
    </button>
  );
}

function navFor(user) {
  const items = [{ to: '/', label: 'Dashboard', short: 'Home', icon: LayoutDashboard, end: true }];
  if (can.sample(user)) items.push({ to: '/sample', label: 'Sample', icon: Camera });
  if (can.review(user)) items.push({ to: '/review', label: 'Review', icon: Stethoscope, badge: true });
  if (can.evaluate(user)) items.push({ to: '/evaluation', label: 'Evaluation', short: 'Results', icon: FlaskConical });
  if (can.admin(user)) items.push({ to: '/maintenance', label: 'Maintenance', short: 'Manage', icon: Wrench });
  if (user.role === 'caretaker') items.push({ to: '/faqs', label: 'FAQs', icon: CircleHelp });
  return items;
}

const PAGE_TITLES = [
  ['/ponds/', 'Pond'], ['/rounds/', 'Sampling round'], ['/sample', 'New sampling round'], ['/review', 'Review queue'],
  ['/evaluation', 'Evaluation'], ['/maintenance', 'Maintenance'], ['/faqs', 'FAQs'], ['/about', 'About Us'],
  ['/profile', 'Profile'],
];
const pageTitle = (path) => (path === '/' ? 'Dashboard' : (PAGE_TITLES.find(([p]) => path.startsWith(p)) || [, ''])[1]);

export default function Shell() {
  const { user, system, loading, logout } = useAuth();
  const location = useLocation();
  const queue = useResource(user && can.review(user) ? '/api/review/queue' : null, { interval: 30000 });
  if (loading) return <div className="content"><Loading /></div>;
  if (!user) {
    if (location.pathname === '/') return <Navigate to="/welcome" replace />;
    return <Navigate to={`/login?next=${encodeURIComponent(location.pathname)}`} replace />;
  }
  const pending = queue.data ? queue.data.fish.length + queue.data.rounds.length : 0;
  const NAV = navFor(user);

  return (
    <>
      <a href="#main" className="skip-link">Skip to content</a>
      <div className="shell">
        <aside className="sidebar" aria-label="Main navigation">
          <Link to="/" className="brand">
            <span className="brand-mark"><FishMark /></span>
            <span>Tilapiers<small>Fish health · weight · harvest</small></span>
          </Link>
          <nav className="sidenav">
            {NAV.map(({ to, label, icon: Icon, end, badge }) => (
              <NavLink key={to} to={to} end={end}>
                <Icon size={19} aria-hidden="true" />
                {label}
                {badge && pending > 0 && <span className="nav-count" aria-label={`${pending} waiting`}>{pending}</span>}
              </NavLink>
            ))}
            <span className="sidenav-label">Help</span>
            {user.role !== 'caretaker' && (
              <NavLink to="/faqs"><CircleHelp size={19} aria-hidden="true" />FAQs</NavLink>
            )}
            <NavLink to="/about"><BookOpen size={19} aria-hidden="true" />About Us</NavLink>
          </nav>
          <div className="sidebar-foot">
            <Link to="/profile" className="user-chip">
              <UserRound size={18} aria-hidden="true" />
              <span>{user.full_name}<small>{ROLE_LABEL[user.role]}</small></span>
            </Link>
            <span className="subtle">
              <ClipboardCheck size={14} aria-hidden="true" style={{ verticalAlign: '-2px' }} /> Screening and
              decision support only: not a diagnosis, and not a harvest decision.
            </span>
          </div>
        </aside>

        <div className="main">
          <header className="topbar">
            <Link to="/" className="brand brand-mobile" aria-label="Tilapiers home">
              <span className="brand-mark"><FishMark /></span>
              <span>Tilapiers</span>
            </Link>
            <span className="topbar-title">{pageTitle(location.pathname)}</span>
            {system?.demo && (
              <span className="demo-pill" role="note" tabIndex={0}>
                <Info size={14} aria-hidden="true" />
                Demo mode
                <span className="demo-pill-tip">The two seeded ponds and their past rounds are example data, labeled
                  “Demo data”. Photos you upload are processed for real.</span>
              </span>
            )}
            <span className="topbar-spacer" />
            {can.sample(user) && location.pathname !== '/' && !location.pathname.startsWith('/sample') && (
              <Link to="/sample" className="btn primary sm topbar-cta"><Plus size={16} aria-hidden="true" />New round</Link>
            )}
            <ThemeToggle />
            <Link to="/profile" className="btn ghost icon topbar-user" aria-label={`Profile: ${user.full_name}`}>
              <UserRound size={20} aria-hidden="true" />
            </Link>
            <button type="button" className="btn ghost icon" onClick={logout} aria-label="Log out">
              <LogOut size={20} aria-hidden="true" />
            </button>
          </header>
          <main id="main" className="content" tabIndex={-1}>
            <Outlet />
          </main>
        </div>

        <nav className="bottomnav" aria-label="Main navigation">
          {NAV.slice(0, 5).map(({ to, label, short, icon: Icon, end, badge }) => (
            <NavLink key={to} to={to} end={end} aria-label={label}>
              <Icon size={22} aria-hidden="true" />
              <span aria-hidden="true">{short || label}</span>
              {badge && pending > 0 && <span className="nav-badge" aria-label={`${pending} waiting`}>{pending > 99 ? '99+' : pending}</span>}
            </NavLink>
          ))}
        </nav>
      </div>
    </>
  );
}

/** Wraps a page that only some roles may open. */
export function RoleGate({ allow, children }) {
  const { user } = useAuth();
  if (!allow(user)) return <Navigate to="/" replace />;
  return children;
}
