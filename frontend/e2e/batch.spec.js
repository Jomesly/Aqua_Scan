import { expect } from '@playwright/test';
import { fileURLToPath } from 'node:url';
import { apiJSON, expectAccessible, openRoute, test } from './fixtures.js';

// The web demo set documents single-fish photos. Test the real upload contract
// with one of those photos without assuming how many instances the model finds.
const batchPhoto = fileURLToPath(new URL('../../docs/demo-photos/fish5-no-defect-sideA.jpg', import.meta.url));

for (const viewport of [{ width: 390, height: 844 }, { width: 1280, height: 800 }]) {
  test.describe(`batch capture at ${viewport.width}x${viewport.height}`, () => {
    test.use({ viewport });

    test('starts in single mode, creates a batch round, and handles a real photo upload', async ({ app }) => {
      test.setTimeout(90_000);
      const start = app.getByRole('button', { name: 'Start round' });
      await openRoute(app, '/sample', start);
      const modes = app.getByRole('radiogroup', { name: 'Capture mode' });
      await expect(modes.getByRole('radio', { name: 'Single fish' })).toBeChecked();
      await modes.getByText('Batch photo', { exact: true }).click();
      await expect(modes.getByRole('radio', { name: 'Batch photo' })).toBeChecked();
      await app.locator('.pond-pick label').filter({ hasText: 'Pond 1' }).click();
      await start.click();
      await expect(app).toHaveURL(/\/rounds\/\d+$/);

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
        healthy_count: expect.any(Number), flagged_count: expect.any(Number),
        fish: expect.any(Array), reasons: expect.any(Array),
      }));
      expect(batch.fish_count).toBeGreaterThanOrEqual(0);
      expect(batch.fish).toHaveLength(batch.fish_count);
      expect(batch.healthy_count + batch.flagged_count).toBeLessThanOrEqual(batch.fish_count);
      expect(round.fish).toHaveLength(batch.fish_count);
      if (batch.fish_count) {
        const image = capture.getByRole('img', { name: /Batch photo 1/ });
        await expect(capture.locator('.batch-answer')).toContainText(`${batch.fish_count} fish counted`);
        await expect(image).toHaveAttribute('src', batch.annotated_url);
        await image.scrollIntoViewIfNeeded();
        await expect.poll(() => image.evaluate((element) => element.naturalWidth)).toBeGreaterThan(0);
        await expect(capture.locator('ol.batch-fish li')).toHaveCount(batch.fish_count);
      } else {
        expect(batch.annotated_url).toBeNull();
        await expect(capture.getByText(/No (?:tilapia|fish)/i)).toBeVisible();
      }
      await expectAccessible(app);
    });
  });
}

test('the completed desktop round table labels a fish from a batch photo', async ({ app }) => {
  await app.setViewportSize({ width: 1280, height: 800 });
  const path = process.env.TILAPIERS_E2E_COMPLETED;
  const round = await apiJSON(app.request, 'get', path);
  const draft = await apiJSON(app.request, 'get', process.env.TILAPIERS_E2E_DRAFT);
  const [fish] = draft.fish;
  const [photo] = fish.photos;
  // Use fixed metadata so the table assertion is independent of model detections.
  await app.route(`**/api${path}`, (route) => route.fulfill({
    json: {
      ...round,
      capture_mode: 'batch',
      fish: [{ ...fish, code: 'B2-03', photos: [{ ...photo, batch: { n: 2, index: 3 } }] }],
    },
  }));

  const row = app.getByRole('table').getByRole('row').filter({ hasText: 'B2-03' });
  await openRoute(app, path, row);
  await expect(row.getByRole('cell').getByText('Batch photo 2 · #3', { exact: true })).toBeVisible();
  await expect(row.getByText(/of 2 photos/)).toHaveCount(0);
});
