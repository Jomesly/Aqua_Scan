import assert from 'node:assert/strict';
import test from 'node:test';
import {
  BATCH_CLASS, DEFAULT_NMS_IOU, DEFAULT_SEG_CONF, MAX_BATCH_FISH, STATUS_COUNTED,
  batchReasons, formatBatchAnswer, formatSegConf, summarizeBatch,
} from './batchPostProcess.js';

test('uses the batch segmenter defaults and tilapia counting labels', () => {
  assert.equal(DEFAULT_SEG_CONF, 0.45);
  assert.equal(DEFAULT_NMS_IOU, 0.55);
  assert.equal(MAX_BATCH_FISH, 50);
  assert.equal(BATCH_CLASS, 'Tilapia');
  assert.equal(STATUS_COUNTED, 'Counted');
});

test('summarizes only the number of batch fish, including legacy fish', () => {
  assert.deepEqual(summarizeBatch([{ status: 'Counted' }, { status: 'Flagged' }, { status: 'Healthy' }]),
    { fish_count: 3 });
  assert.deepEqual(summarizeBatch([]), { fish_count: 0 });
  assert.deepEqual(summarizeBatch(undefined), { fish_count: 0 });
});

test('formats tilapia counts and ignores legacy screening totals', () => {
  const summary = { fish_count: 5, healthy_count: 2, flagged_count: 2, unscreened_count: 1 };
  assert.equal(formatBatchAnswer(summary), '5 tilapia counted');
  assert.equal(formatBatchAnswer({ fish_count: 1 }), '1 tilapia counted');
  assert.equal(formatBatchAnswer({ fish_count: -2 }), '0 tilapia counted');
  assert.equal(formatBatchAnswer(null), '0 tilapia counted');
});

test('keeps quality and count notes while removing legacy screening notes', () => {
  assert.deepEqual(batchReasons([
    'Quality note: photo is blurry.', '1 fish Not screened: too small.', null,
    'Screening model unavailable.', 'Showing the 50 clearest fish of 61 found.',
  ]), ['Quality note: photo is blurry.', 'Showing the 50 clearest fish of 61 found.']);
  assert.deepEqual(batchReasons('not a list'), []);
});

test('formats only valid numerical segmenter confidences as whole percents', () => {
  assert.equal(formatSegConf(0.866), '87%');
  assert.equal(formatSegConf(0), '0%');
  assert.equal(formatSegConf(1), '100%');
  for (const invalid of [null, undefined, '0.86', NaN, Infinity, -0.01, 1.01]) {
    assert.equal(formatSegConf(invalid), null);
  }
});
