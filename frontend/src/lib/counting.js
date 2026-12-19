/**
 * Pure formatting helpers for Smart Capture auto-detection and group-photo hand-count comparison.
 */

export function formatCountDiff(systemCount, handCount) {
  if (systemCount == null || Number.isNaN(Number(systemCount))) return null;
  const sys = Number(systemCount);
  if (handCount === null || handCount === undefined || handCount === '' || Number.isNaN(Number(handCount))) {
    return `System: ${sys}`;
  }
  const hand = Number(handCount);
  const diff = sys - hand;
  const diffText = diff === 0 ? '0 (exact)' : diff > 0 ? `+${diff}` : `${diff}`;
  return `System: ${sys} · Hand: ${hand} · Diff: ${diffText}`;
}

export function captureLabel(detectedMode) {
  if (detectedMode === 'single') return '1 fish detected';
  if (detectedMode === 'batch') return 'Group photo detected';
  if (detectedMode === 'none') return 'No fish detected';
  return 'Auto-detect';
}

export function captureModeLabel(mode) {
  if (mode === 'auto') return 'Auto-detect';
  if (mode === 'batch') return 'Group photo';
  return 'Single fish';
}
