import { Link } from 'react-router-dom';
import {
  ArrowRight, Camera, CheckCircle2, ClipboardCheck, Download, Eraser, LineChart, Ruler, Scale, ShieldCheck,
  Stethoscope, UserRound, Wrench,
} from 'lucide-react';
import { motion, useReducedMotion } from 'framer-motion';
import { FishMark, ThemeToggle } from '../components/Shell';
import { EASE_OUT, MotionLink, Reveal, SPRING_PRESS, TAP } from '../components/Motion';
import { useAuth } from '../lib/auth';

/* Motion here only swaps existing elements for motion.<same tag> with the same class: the landing layout,
   DOM tree and .lp-* styles stay exactly as they were. */
const press = { whileTap: TAP, transition: SPRING_PRESS };
/* Fade-only reveal for cards that own a CSS hover transform (an inline transform would cancel it). */
const fadeIn = (reduce, delay = 0) => ({
  initial: reduce ? false : { opacity: 0 },
  whileInView: { opacity: 1 },
  viewport: { once: true, amount: 0.15 },
  transition: { duration: 0.5, ease: EASE_OUT, delay },
});

const PROOF = [
  { value: '0.90', label: 'detector precision on held-out test photos' },
  { value: '~150 ms', label: 'to screen one photo on a laptop CPU' },
  { value: '5', label: 'harvest indicators checked every round' },
  { value: '20', label: 'fish per sampling round, both sides' },
];

const STEPS = [
  {
    icon: Camera,
    title: 'Take a photo — single or group',
    body: 'Upload a photo of one fish or a whole group on a plain surface. Smart Capture auto-detects whether to prompt for Side B or outline, number, and count every tilapia in the frame.',
  },
  {
    icon: Ruler,
    title: 'Hybrid YOLO screens & counts',
    body: 'YOLO11s-seg outlines and counts crowded groups while YOLOv8s flags visible skin erosion and red sores. Manual scale weight and ruler length compute condition factor K.',
  },
  {
    icon: Stethoscope,
    title: 'Review results & hand counts',
    body: 'Each fish shows its defect flag and Health status right away, group photos compare system counts against hand counts, and completed rounds update pond readiness.',
  },
];

const ROLES = [
  {
    icon: UserRound,
    name: 'At the pond',
    items: ['Start a sampling round with auto-detect capture', 'Single fish (Side A & B) or group photo counting', 'Retake a photo while the fish is still out'],
  },
  {
    icon: Stethoscope,
    name: 'Checking results',
    items: ['Confirm or correct flagged fish', 'Compare system fish counts against hand counts', 'Track agreement and round history over time'],
  },
  {
    icon: Wrench,
    name: 'Settings',
    items: ['Add and archive ponds', 'Tune screening & counting cutoffs with BFAR', 'Back up and restore records and photos'],
  },
];

function HeroPreview() {
  const reduce = useReducedMotion();
  return (
    <motion.div className="lp-preview" aria-hidden="true"
      initial={reduce ? false : { opacity: 0, y: 24, scale: 0.98 }} animate={{ opacity: 1, y: 0, scale: 1 }}
      transition={{ duration: 0.7, ease: EASE_OUT, delay: 0.15 }}>
      <div className="lp-window">
        <div className="lp-window-bar"><i /><i /><i /><span>tilapiers · Fish 7 of 20</span></div>
        <div className="lp-shot">
          <img src="/landing/fish-erosion.jpg" alt="" width="452" height="309" />
          <motion.span className="lp-box"
            initial={reduce ? false : { opacity: 0, scale: 1.08 }} animate={{ opacity: 1, scale: 1 }}
            transition={{ duration: 0.6, ease: EASE_OUT, delay: 0.7 }}><b>Skin erosion · 78%</b></motion.span>
        </div>
        <div className="lp-measure">
          <div><small>Length</small><strong>28.5<em>cm</em></strong></div>
          <div><small>Weight</small><strong>329<em>g</em></strong></div>
          <div><small>Condition K</small><strong>1.42</strong></div>
        </div>
      </div>

      <div className="lp-float lp-float-pond">
        <div className="lp-float-head">
          <strong>Pond 1 · Earthen</strong>
          <span className="badge tone-good"><CheckCircle2 size={14} />Ready</span>
        </div>
        <svg viewBox="0 0 220 64" className="lp-spark">
          <defs>
            <linearGradient id="lpFill" x1="0" x2="0" y1="0" y2="1">
              <stop offset="0" stopColor="var(--primary)" stopOpacity="0.28" />
              <stop offset="1" stopColor="var(--primary)" stopOpacity="0" />
            </linearGradient>
          </defs>
          <line x1="0" x2="220" y1="14" y2="14" className="lp-target" />
          <path d="M4 60 L56 55 L110 42 L164 26 L216 9 L216 64 L4 64 Z" fill="url(#lpFill)" />
          <path d="M4 60 L56 55 L110 42 L164 26 L216 9" className="lp-line" />
          <circle cx="216" cy="9" r="4" className="lp-dot" />
        </svg>
        <div className="lp-float-stats">
          <span><b>351 g</b> avg weight</span>
          <span><b>527 kg</b> biomass</span>
        </div>
      </div>

      <div className="lp-float lp-float-queue">
        <ClipboardCheck size={18} />
        <div><strong>2 fish need action</strong><small>Pond 2 · Sep 11</small></div>
      </div>
    </motion.div>
  );
}

export default function Landing() {
  const { user } = useAuth();
  const reduce = useReducedMotion();
  const primary = user
    ? { to: '/', label: 'Open your dashboard' }
    : { to: '/login', label: 'Try the live demo' };

  return (
    <div className="lp">
      <a href="#lp-main" className="skip-link">Skip to content</a>
      <header className="lp-nav">
        <div className="lp-container lp-nav-inner">
          <Link to="/welcome" className="brand" aria-label="Tilapiers home">
            <span className="brand-mark"><FishMark /></span>
            <span>Tilapiers</span>
          </Link>
          <nav className="lp-links" aria-label="Product">
            <a href="#how">How it works</a>
            <a href="#features">Features</a>
            <a href="#teams">For your team</a>
          </nav>
          <div className="lp-nav-actions">
            <ThemeToggle />
            {!user && <Link to="/login" className="btn ghost lp-hide-sm">Log in</Link>}
            <MotionLink to={primary.to} className="btn primary" {...press}>{user ? 'Dashboard' : 'Try the demo'}</MotionLink>
          </div>
        </div>
      </header>

      <main id="lp-main">
        <section className="lp-hero">
          <div className="lp-container lp-hero-grid">
            <motion.div className="lp-hero-copy"
              initial={reduce ? false : { opacity: 0, y: 16 }} animate={{ opacity: 1, y: 0 }}
              transition={{ duration: 0.6, ease: EASE_OUT }}>
              <span className="lp-eyebrow"><span className="lp-dot-live" />CS 401 – Thesis 2 · Hybrid YOLOv11 Web Framework</span>
              <h1>Health monitoring and batch identification for Nile tilapia ponds.</h1>
              <p className="lp-lede">
                Take a photo with your phone. Tilapiers auto-detects single fish (screening both sides for skin
                defects) or group photos (outlining, numbering, and counting every fish), round after round.
              </p>
              <div className="lp-cta">
                <MotionLink to={primary.to} className="btn primary lp-btn-lg" {...press}>{primary.label}<ArrowRight size={18} aria-hidden="true" /></MotionLink>
                <motion.a href="#how" className="btn lp-btn-lg" {...press}>See how it works</motion.a>
              </div>
              <p className="lp-trust">
                <ShieldCheck size={16} aria-hidden="true" />
                Built with BFAR. Runs in the browser of the phone you already carry to the pond.
              </p>
            </motion.div>
            <HeroPreview />
          </div>
        </section>

        <section className="lp-proof" aria-label="Results">
          <div className="lp-container lp-proof-grid">
            {PROOF.map((p, i) => (
              <Reveal key={p.label} delay={i * 0.06} y={12}>
                <strong>{p.value}</strong>
                <span>{p.label}</span>
              </Reveal>
            ))}
          </div>
        </section>

        <section id="how" className="lp-section">
          <div className="lp-container">
            <Reveal className="lp-head">
              <span className="lp-kicker">How it works</span>
              <h2>From the pond to a decision in three steps.</h2>
            </Reveal>
            <ol className="lp-steps">
              {STEPS.map(({ icon: Icon, title, body }, i) => (
                <Reveal as="li" key={title} delay={i * 0.08}>
                  <span className="lp-step-num">{String(i + 1).padStart(2, '0')}</span>
                  <Icon size={22} aria-hidden="true" className="lp-step-icon" />
                  <h3>{title}</h3>
                  <p>{body}</p>
                </Reveal>
              ))}
            </ol>
          </div>
        </section>

        <section id="features" className="lp-section lp-section-tint">
          <div className="lp-container">
            <Reveal className="lp-head">
              <span className="lp-kicker">Features</span>
              <h2>The numbers a pond manager asks for, from a photo and a scale.</h2>
            </Reveal>
            <div className="lp-bento">
              <motion.article className="lp-tile lp-tile-photo" {...fadeIn(reduce)}>
                <div className="lp-tile-copy">
                  <Eraser size={20} aria-hidden="true" />
                  <h3>Skin-defect screening</h3>
                  <p>Each fish is marked Healthy, Skin erosion or Red sores, with the model’s confidence and a clear
                    health status. It screens; it does not diagnose.</p>
                </div>
                <figure className="lp-tile-img">
                  <img src="/landing/fish-healthy.jpg" alt="A healthy Nile tilapia on a white surface, screened as Healthy" width="640" height="640" />
                  <figcaption className="badge tone-good"><ShieldCheck size={14} aria-hidden="true" />Healthy · 94%</figcaption>
                </figure>
              </motion.article>

              <motion.article className="lp-tile" {...fadeIn(reduce, 0.06)}>
                <Scale size={20} aria-hidden="true" />
                <h3>Weight and condition</h3>
                <p>Scale weight and ruler length give each fish its condition factor K and the pond its biomass.</p>
                <div className="lp-mini-stat"><strong>329 g</strong><span>weighed · 28.5 cm</span></div>
              </motion.article>

              <motion.article className="lp-tile" {...fadeIn(reduce, 0.12)}>
                <ClipboardCheck size={20} aria-hidden="true" />
                <h3>Harvest readiness</h3>
                <ul className="lp-checks">
                  <li><CheckCircle2 size={16} aria-hidden="true" />80% of fish at 300 g or more</li>
                  <li><CheckCircle2 size={16} aria-hidden="true" />Weight CV 13%, under 25%</li>
                  <li><CheckCircle2 size={16} aria-hidden="true" />Condition factor K 1.47</li>
                </ul>
              </motion.article>

              <motion.article className="lp-tile lp-tile-wide" {...fadeIn(reduce, 0.06)}>
                <div>
                  <LineChart size={20} aria-hidden="true" />
                  <h3>Growth curve per pond</h3>
                  <p>Every completed round adds a point. Tilapiers fits the curve and shows when the pond
                    crosses your target size.</p>
                </div>
                <svg viewBox="0 0 320 120" className="lp-growth" aria-hidden="true">
                  <line x1="0" x2="320" y1="30" y2="30" className="lp-target" />
                  <text x="4" y="24">target 300 g</text>
                  <path d="M10 112 C 80 106, 130 92, 180 70 S 270 26, 312 14" className="lp-line" />
                  {[[10, 112], [80, 104], [150, 84], [230, 46], [312, 14]].map(([x, y]) => (
                    <circle key={x} cx={x} cy={y} r="4.5" className="lp-dot" />
                  ))}
                </svg>
              </motion.article>

              <motion.article className="lp-tile" {...fadeIn(reduce, 0.12)}>
                <Download size={20} aria-hidden="true" />
                <h3>Your data, exportable</h3>
                <p>Download fish and round records as CSV for reports, audits or your own analysis.</p>
              </motion.article>
            </div>
          </div>
        </section>

        <section id="teams" className="lp-section">
          <div className="lp-container">
            <Reveal className="lp-head">
              <span className="lp-kicker">For the operator</span>
              <h2>One account, one record of every pond.</h2>
            </Reveal>
            <div className="lp-roles">
              {ROLES.map(({ icon: Icon, name, items }, i) => (
                <motion.article key={name} className="lp-role" {...fadeIn(reduce, i * 0.06)}>
                  <span className="lp-role-icon"><Icon size={20} aria-hidden="true" /></span>
                  <h3>{name}</h3>
                  <ul>
                    {items.map((t) => <li key={t}>{t}</li>)}
                  </ul>
                </motion.article>
              ))}
            </div>
          </div>
        </section>

        <section className="lp-section">
          <div className="lp-container">
            <Reveal className="lp-band" y={14}>
              <div>
                <h2>See it on a real pond record.</h2>
                <p>The demo has two seeded ponds with five rounds each. Log in with the demo operator account
                  and upload your own photos.</p>
              </div>
              <MotionLink to={primary.to} className="btn lp-btn-lg lp-btn-light" {...press}>{primary.label}<ArrowRight size={18} aria-hidden="true" /></MotionLink>
            </Reveal>
          </div>
        </section>
      </main>

      <footer className="lp-footer">
        <div className="lp-container lp-footer-inner">
          <div className="brand">
            <span className="brand-mark"><FishMark /></span>
            <span>Tilapiers<small>Fish health · weight · harvest</small></span>
          </div>
          <p>Screening and decision support only: not a diagnosis, and not a harvest decision.</p>
          <p className="subtle">College of Computer Studies, Technological Institute of the Philippines, in cooperation with BFAR. © 2026</p>
        </div>
      </footer>
    </div>
  );
}
