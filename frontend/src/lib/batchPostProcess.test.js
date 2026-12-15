import assert from 'node:assert/strict';
import test from 'node:test';
import {
  BATCH_STATUSES, DEFAULT_SEG_CONF, MAX_BATCH_FISH, MODEL_CLASSES,
  batchStatusOf, formatBatchAnswer, summarizeBatch,
} from './batchPostProcess.js';

test('uses the server screening classes, segmentation threshold, and batch limit', () => {
  assert.deepEqual(MODEL_CLASSES, ['Healthy', 'Red sores', 'Skin erosion']);
  assert.deepEqual(BATCH_STATUSES, ['Healthy', 'Flagged', 'Not screened']);
  assert.equal(DEFAULT_SEG_CONF, 0.65);
  assert.equal(MAX_BATCH_FISH, 50);
});

test('classifies both visible defects as flagged and missing or unknown classes as unscreened', () => {
  assert.equal(batchStatusOf('Healthy'), 'Healthy');
  assert.equal(batchStatusOf('Red sores'), 'Flagged');
  assert.equal(batchStatusOf('Skin erosion'), 'Flagged');
  assert.equal(batchStatusOf('Unknown'), 'Not screened');
  assert.equal(batchStatusOf(null), 'Not screened');
});

test('counts healthy, flagged, and unscreened fish independently', () => {
  const fish = ['Healthy', 'Healthy', 'Red sores', 'Skin erosion', null]
    .map((cls) => ({ status: batchStatusOf(cls) }));
  assert.deepEqual(summarizeBatch(fish), {
    fish_count: 5, healthy_count: 2, flagged_count: 2, unscreened_count: 1,
  });
  const empty = { fish_count: 0, healthy_count: 0, flagged_count: 0, unscreened_count: 0 };
  assert.deepEqual(summarizeBatch([]), empty);
  assert.deepEqual(summarizeBatch(undefined), empty);
});

test('formats counts and includes an unscreened count only when positive', () => {
  const summary = { fish_count: 5, healthy_count: 2, flagged_count: 2, unscreened_count: 1 };
  assert.equal(formatBatchAnswer(summary), '5 fish counted · 2 Healthy · 2 Flagged · 1 not screened');
  assert.equal(formatBatchAnswer({ ...summary, fish_count: 4, unscreened_count: 0 }),
    '4 fish counted · 2 Healthy · 2 Flagged');
  assert.equal(formatBatchAnswer(null), '0 fish counted · 0 Healthy · 0 Flagged');
});
