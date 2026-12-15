/**
 * Batch photo mode: pure helpers for the UI. The server runs the batch pipeline (`process_batch_photo()` in
 * backend/tilapiers/vision/pipeline.py) and returns the counts; these helpers word and re-count them.
 */

/** Screening classes, as the server names them (backend/tilapiers/rules/health.py). */
export const MODEL_CLASSES = Object.freeze(['Healthy', 'Red sores', 'Skin erosion']);

export const DEFAULT_SEG_CONF = 0.65;
export const MAX_BATCH_FISH = 50;
export const STATUS_HEALTHY = 'Healthy';
export const STATUS_FLAGGED = 'Flagged';
export const STATUS_NOT_SCREENED = 'Not screened';
export const BATCH_STATUSES = Object.freeze([STATUS_HEALTHY, STATUS_FLAGGED, STATUS_NOT_SCREENED]);

/** Status of one screened fish from its defect class: unknown or missing classes are "Not screened". */
export function batchStatusOf(cls) {
  if (!MODEL_CLASSES.includes(cls)) return STATUS_NOT_SCREENED;
  return cls === STATUS_HEALTHY ? STATUS_HEALTHY : STATUS_FLAGGED;
}

export function summarizeBatch(fish) {
  const list = Array.isArray(fish) ? fish : [];
  const count = (status) => list.filter((f) => f?.status === status).length;
  return {
    fish_count: list.length,
    healthy_count: count(STATUS_HEALTHY),
    flagged_count: count(STATUS_FLAGGED),
    unscreened_count: count(STATUS_NOT_SCREENED),
  };
}

/** "6 fish counted · 4 Healthy · 2 Flagged" (+ " · 1 not screened" only when some were not screened). */
export function formatBatchAnswer(summary) {
  const s = summary || {};
  const n = Number(s.fish_count) || 0;
  const parts = [`${n} fish counted`, `${Number(s.healthy_count) || 0} Healthy`, `${Number(s.flagged_count) || 0} Flagged`];
  const unscreened = Number(s.unscreened_count) || 0;
  if (unscreened > 0) parts.push(`${unscreened} not screened`);
  return parts.join(' · ');
}
