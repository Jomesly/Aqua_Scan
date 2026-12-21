import { expect } from '@playwright/test';
import { fileURLToPath } from 'node:url';
import { apiJSON, expectAccessible, openRoute, test } from './fixtures.js';

// Exercise the real upload with a photo the batch segmenter can identify.
const batchPhoto = fileURLToPath(new URL('../../docs/demo-photos/fish5-no-defect-sideA.jpg', import.meta.url));

async function expectCountingView(app) {
  await expect(app.getByRole('main').getByText(/not screened|needs action|\b0 healthy\b|\b0 flagged\b/i)).toHaveCount(0);
}

async function expectNumberedTilapia(section, confidence) {
  const firstFish = section.getByRole('listitem').first();
  await expect(firstFish.getByText('#1', { exact: true })).toBeVisible();
  await expect(firstFish.getByText('Tilapia', { exact: false })).toBeVisible();
  await expect(firstFish.getByText(`${Math.round(confidence * 100)}%`, { exact: true })).toBeVisible();
}

for (const viewport of [{ width: 390, height: 844 }, { width: 1280, height: 800 }]) {
  test.describe(`batch capture at ${viewport.width}x${viewport.height}`, () => {
    test.use({ viewport });

    test('uploads a real photo, counts tilapia, and completes a count-only round', async ({ app }) => {
      test.setTimeout(90_000);
      const pond = await apiJSON(app.request, 'post', '/ponds', { data: { name: `Batch count ${viewport.width}` } });
      // New rounds default to auto-detect, so a pure legacy batch round is created through the API.
      const round0 = await apiJSON(app.request, 'post', '/rounds', {
        data: { pond_id: pond.id, capture_mode: 'batch' },
      });
      await openRoute(app, `/rounds/${round0.id}`, app.getByRole('region', { name: 'Batch capture' }));

      const capture = app.getByRole('region', { name: 'Batch capture' });
      const input = capture.locator('input[type="file"]#batch-photo-input');
      await expect(capture.locator('label[for="batch-photo-input"]')).toHaveText('Take batch photo');
      const [response] = await Promise.all([
        app.waitForResponse((item) => item.request().method() === 'POST' && item.url().endsWith('/batch-photo')),
        input.setInputFiles(batchPhoto),
      ]);
      expect(response.status()).toBe(200);
      const { batch, round } = await response.json();
      expect(round.capture_mode).toBe('batch');
      expect(batch).toEqual(expect.objectContaining({
        id: expect.any(String), n: 1, fish_count: expect.any(Number),
        fish: expect.any(Array), reasons: expect.any(Array),
      }));
      expect(batch).not.toHaveProperty('healthy_count');
      expect(batch).not.toHaveProperty('flagged_count');
      expect(batch.fish_count).toBeGreaterThan(0);
      expect(batch.fish).toHaveLength(batch.fish_count);
      expect(round.fish).toHaveLength(batch.fish_count);
      expect(batch.fish[0]).toMatchObject({ cls: 'Tilapia', status: 'Counted', conf: batch.fish[0].seg_conf });

      const answer = `${batch.fish_count} tilapia counted`;
      const image = capture.getByRole('img', { name: `Batch photo 1: ${answer}` });
      await expect(capture.getByText(answer, { exact: true })).toBeVisible();
      await expect(image).toHaveAttribute('src', batch.annotated_url);
      await image.scrollIntoViewIfNeeded();
      await expect.poll(() => image.evaluate((element) => element.naturalWidth)).toBeGreaterThan(0);
      await expect(capture.getByRole('listitem')).toHaveCount(batch.fish_count);
      await expectNumberedTilapia(capture, batch.fish[0].seg_conf);
      await expect(capture.getByRole('button', { name: /Delete fish/i })).toHaveCount(0);
      await expectCountingView(app);
      await expectAccessible(app);

      await app.getByRole('button', { name: /^Save & finish/ }).click();
      const finishDialog = app.getByRole('dialog');
      await expect(finishDialog).toBeVisible();
      await finishDialog.getByRole('button', { name: 'Save & finish' }).click();
      const completed = app.getByRole('region', { name: 'Batch photos' });
      await expect(completed.getByText(answer, { exact: true }).first()).toBeVisible();
      await expectNumberedTilapia(completed, batch.fish[0].seg_conf);
      await expect(completed.getByRole('button', { name: /Delete (?:group photo|batch)/i })).toHaveCount(0);
      await expectCountingView(app);
      await expectAccessible(app);

      await openRoute(app, `/ponds/${pond.id}`, app.getByRole('heading', { name: pond.name, exact: true }));
      await expect(app.getByText('Health: Count only', { exact: true }).first()).toBeVisible();
      await expect(app.getByText(answer, { exact: true }).first()).toBeVisible();
      await expectCountingView(app);
    });
  });
}

test('new rounds default to auto-detect with no upfront capture mode picker', async ({ app }) => {
  await app.setViewportSize({ width: 1280, height: 800 });
  const pond = await apiJSON(app.request, 'post', '/ponds', { data: { name: 'Auto default pond' } });
  const start = app.getByRole('button', { name: 'Start scanning' });
  await openRoute(app, `/sample?pond=${pond.id}`, start);
  await expect(app.getByRole('radiogroup', { name: 'Capture mode' })).toHaveCount(0);
  await start.click();
  await expect(app).toHaveURL(/\/rounds\/\d+$/);
  const [, id] = new URL(app.url()).pathname.match(/^\/rounds\/(\d+)$/);
  const round = await apiJSON(app.request, 'get', `/rounds/${id}`);
  expect(round.capture_mode).toBe('auto');
  await expect(app.getByRole('region', { name: 'Take or choose photo' })).toBeVisible();
});

test('completed legacy batches show the raw photo and segmenter confidence', async ({ app }) => {
  await app.setViewportSize({ width: 1280, height: 800 });
  const path = process.env.TILAPIERS_E2E_COMPLETED;
  const round = await apiJSON(app.request, 'get', path);
  const draft = await apiJSON(app.request, 'get', process.env.TILAPIERS_E2E_DRAFT);
  const [fish] = draft.fish;
  const [photo] = fish.photos;
  const batch = {
    id: 'legacy-batch', n: 2, fish_count: 1, reasons: ['1 fish not screened: too small.'],
    annotated_url: null, raw_url: photo.url,
  };
  // Replay legacy fields independently of what the current model returns.
  await app.route(`**/api${path}`, (route) => route.fulfill({
    json: {
      ...round,
      capture_mode: 'batch',
      batches: [batch],
      fish: [{
        ...fish, code: 'B2-01', cls: 'Red sores', conf: 0.96, status: 'Needs action',
        photos: [{ ...photo, batch: { ...batch, index: 1, cls: 'Red sores', seg_conf: 0.82, status: 'Flagged' } }],
      }],
    },
  }));

  const completed = app.getByRole('region', { name: 'Batch photos' });
  await openRoute(app, path, completed);
  const image = completed.getByRole('img', { name: 'Batch photo 2: 1 tilapia counted' });
  await expect(image).toHaveAttribute('src', photo.url);
  await image.scrollIntoViewIfNeeded();
  await expect.poll(() => image.evaluate((element) => element.naturalWidth)).toBeGreaterThan(0);
  await expectNumberedTilapia(completed, 0.82);
  await expect(completed.getByText(/Red sores|96%|Flagged/)).toHaveCount(0);
  await expectCountingView(app);
});
