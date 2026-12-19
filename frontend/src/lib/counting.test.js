import assert from 'node:assert/strict';
import test from 'node:test';
import { captureLabel, captureModeLabel, formatCountDiff } from './counting.js';

test('count differences use system minus hand and preserve a hand count of zero', () => {
  assert.equal(formatCountDiff(6, 6), 'System: 6 · Hand: 6 · Diff: 0 (exact)');
  assert.equal(formatCountDiff(6, 0), 'System: 6 · Hand: 0 · Diff: +6');
  assert.equal(formatCountDiff('6', '8'), 'System: 6 · Hand: 8 · Diff: -2');
});

test('missing or invalid hand counts show the system count alone', () => {
  for (const hand of [undefined, null, '', 'invalid']) {
    assert.equal(formatCountDiff(0, hand), 'System: 0');
  }
  for (const system of [undefined, null, 'invalid']) {
    assert.equal(formatCountDiff(system, 2), null);
  }
});

test('capture results use distinct single, group, and no-fish labels', () => {
  assert.equal(captureLabel('single'), '1 fish detected');
  assert.equal(captureLabel('batch'), 'Group photo detected');
  assert.equal(captureLabel('none'), 'No fish detected');
  assert.equal(captureLabel(undefined), 'Auto-detect');
});

test('round capture labels support both legacy modes and auto', () => {
  assert.equal(captureModeLabel('auto'), 'Auto-detect');
  assert.equal(captureModeLabel('batch'), 'Group photo');
  assert.equal(captureModeLabel('single'), 'Single fish');
  assert.equal(captureModeLabel(undefined), 'Single fish');
});
