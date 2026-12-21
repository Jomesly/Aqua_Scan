import { useState } from 'react';
import { Link, Navigate, useNavigate, useSearchParams } from 'react-router-dom';
import { ArrowLeft, LogIn, Scale, ShieldCheck, Sprout } from 'lucide-react';
import { motion, useReducedMotion } from 'framer-motion';
import { FishMark, ThemeToggle } from '../components/Shell';
import { Button, Field, Notice, PasswordInput } from '../components/ui';
import { EASE_OUT, SPRING_PRESS, TAP } from '../components/Motion';
import { useAuth } from '../lib/auth';

function safeNext(raw) {
  if (!raw || !raw.startsWith('/') || raw.startsWith('//') || raw.startsWith('/\\') || raw.startsWith('/login')) {
    return '/';
  }
  return raw;
}

export default function Login() {
  const { user, system, login } = useAuth();
  const [params] = useSearchParams();
  const navigate = useNavigate();
  const [form, setForm] = useState({ username: '', password: '' });
  const [fieldErrors, setFieldErrors] = useState({});
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);
  const reduce = useReducedMotion();
  const next = safeNext(params.get('next'));

  if (user) return <Navigate to={next} replace />;

  const submit = async (e) => {
    e.preventDefault();
    const errs = {};
    if (!form.username.trim()) errs.username = 'Enter your username.';
    if (!form.password) errs.password = 'Enter your password.';
    if (Object.keys(errs).length) {
      setFieldErrors(errs);
      setError(null);
      document.getElementById(errs.username ? 'username' : 'password')?.focus();
      return;
    }
    setFieldErrors({});
    setBusy(true);
    setError(null);
    try {
      await login(form.username, form.password);
      navigate(next, { replace: true });
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="login-wrap">
      <motion.aside className="login-panel" aria-label="About Tilapiers"
        initial={reduce ? false : { opacity: 0 }} animate={{ opacity: 1 }} transition={{ duration: 0.6, ease: EASE_OUT }}>
        <div className="login-panel-brand">
          <span className="brand-mark lg"><FishMark size={46} /></span>
          <span>Tilapiers</span>
        </div>
        <div className="login-panel-copy">
          <h2>Health monitoring and batch identification for Nile tilapia ponds.</h2>
          <ul>
            <li><ShieldCheck size={18} aria-hidden="true" />YOLO11s-seg outlines &amp; counts group photos; YOLOv8s screens skin defects on Side A &amp; B</li>
            <li><Scale size={18} aria-hidden="true" />Flags visible skin defects and tracks weight, condition K, and hand-count checks</li>
            <li><Sprout size={18} aria-hidden="true" />Tracks growth and harvest readiness across ponds, round by round</li>
          </ul>
        </div>
        <p className="login-panel-foot">CS 401 – Thesis 2 · College of Computer Studies, Technological Institute of the Philippines, with BFAR</p>
      </motion.aside>
      <main className="login-main">
        <Link to="/welcome" className="back-link login-back"><ArrowLeft size={16} aria-hidden="true" />Product overview</Link>
        <div className="login-theme"><ThemeToggle /></div>
        <motion.div className="login-card"
          initial={reduce ? false : { opacity: 0, y: 14 }} animate={{ opacity: 1, y: 0 }}
          transition={{ duration: 0.5, ease: EASE_OUT, delay: 0.08 }}>
          <div className="login-brand">
            <span className="brand-mark lg"><FishMark size={46} /></span>
            <span>Tilapiers</span>
          </div>
          <div>
            <h1>Log in</h1>
            <p className="muted login-lede">Sign in with your operator account.</p>
          </div>
          <form onSubmit={submit} className="stack" noValidate>
            <Field label="Username" htmlFor="username" error={fieldErrors.username}>
              <input id="username" className="input" autoComplete="username" autoCapitalize="none" required
                value={form.username}
                onChange={(e) => {
                  setForm({ ...form, username: e.target.value });
                  if (fieldErrors.username) setFieldErrors((f) => ({ ...f, username: null }));
                }} />
            </Field>
            <Field label="Password" htmlFor="password" error={fieldErrors.password}>
              <PasswordInput id="password" autoComplete="current-password" required
                value={form.password}
                onChange={(e) => {
                  setForm({ ...form, password: e.target.value });
                  if (fieldErrors.password) setFieldErrors((f) => ({ ...f, password: null }));
                }} />
            </Field>
            {error && <Notice kind="error">{error}</Notice>}
            <Button type="submit" className="primary block" busy={busy} icon={LogIn}>Log in</Button>
          </form>
          {system?.demo_accounts?.length > 0 && (
            <div className="demo-accounts">
              <p className="subtle">Demo account. Tap it to fill in the form:</p>
              <div className="row wrap">
                {system.demo_accounts.map((a) => (
                  <motion.button key={a.username} type="button" className="btn sm" whileTap={TAP} transition={SPRING_PRESS}
                    onClick={() => { setForm({ username: a.username, password: a.password }); setFieldErrors({}); setError(null); }}>
                    Operator
                  </motion.button>
                ))}
              </div>
            </div>
          )}
        </motion.div>
        <p className="subtle login-foot">CS 401 – Thesis 2 · College of Computer Studies, Technological Institute of the Philippines, with BFAR</p>
      </main>
    </div>
  );
}
