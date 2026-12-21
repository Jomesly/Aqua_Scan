/**
 * Batch photo mode: pure helpers for the UI. Batch mode identifies and COUNTS tilapia only; visual lesion
 * screening stays in single-fish mode. The server runs the batch pipeline (`process_batch_photo()` in
 * backend/tilapiers/vision/pipeline.py) and returns the count; these helpers word and re-count it.
 */

/** Batch segmenter defaults, kept in sync with backend/tilapiers/vision/segmentation.py. */
export const DEFAULT_SEG_CONF = 0.45;
export const DEFAULT_NMS_IOU = 0.55;
export const MAX_BATCH_FISH = 50;
export const BATCH_CLASS = 'Tilapia';
export const STATUS_COUNTED = 'Counted';
/** Shown wherever a batch round would otherwise carry a health verdict. */
export const BATCH_SCREENING_NOTE = 'Batch photos count tilapia only. Visual lesion screening runs automatically on single-fish photos.';

const unitConf = (v) => (typeof v === 'number' && Number.isFinite(v) && v >= 0 && v <= 1 ? v : null);

// Older batch results screened every fish; their screening notes no longer apply to a count.
const SCREENING_NOTE_RE = /not screened|screening model/i;

/** Batch notes worth showing: strings only, without the older per-fish screening notes. */
export function batchReasons(reasons) {
  return (Array.isArray(reasons) ? reasons : []).filter((x) => typeof x === 'string' && !SCREENING_NOTE_RE.test(x));
}

export function summarizeBatch(fish) {
  return { fish_count: Array.isArray(fish) ? fish.length : 0 };
}

/** "6 tilapia counted" (tilapia is its own plural). */
export function formatBatchAnswer(summary) {
  const n = Math.max(0, Math.trunc(Number(summary?.fish_count) || 0));
  return `${n} tilapia counted`;
}

/** Segmenter confidence as a whole percent ("87%"), or null when it is not a 0..1 number. */
export function formatSegConf(conf) {
  const c = unitConf(conf);
  return c === null ? null : `${Math.round(c * 100)}%`;
}
