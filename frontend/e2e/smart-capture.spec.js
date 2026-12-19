import { expect } from '@playwright/test';
import { readdir, readFile } from 'node:fs/promises';
import { apiJSON, demoPhotos, expectAccessible, openRoute, test } from './fixtures.js';

async function groupCollage(page) {
  const directory = new URL('../../docs/demo-photos/', import.meta.url);
  const files = (await readdir(directory)).filter((name) => name.endsWith('-sideA.jpg')).sort();
  expect(files).toHaveLength(6);
  const sources = await Promise.all(files.map(async (name) => (
    `data:image/jpeg;base64,${(await readFile(new URL(name, directory))).toString('base64')}`
  )));
  const jpeg = await page.evaluate(async (images) => {
    const canvas = document.createElement('canvas');
    canvas.width = 1800;
    canvas.height = 1200;
    const ctx = canvas.getContext('2d');
    ctx.fillStyle = '#efefef';
    ctx.fillRect(0, 0, canvas.width, canvas.height);
    const tiles = await Promise.all(images.map(async (src) => {
      const image = new Image();
      image.src = src;
      await image.decode();
      return image;
    }));
    tiles.forEach((image, i) => {
      const scale = 576 / Math.max(image.naturalWidth, image.naturalHeight);
      const width = image.naturalWidth * scale;
      const height = image.naturalHeight * scale;
      ctx.drawImage(image, (i % 3) * 600 + (600 - width) / 2, Math.floor(i / 3) * 600 + (600 - height) / 2, width, height);
    });
    return canvas.toDataURL('image/jpeg', 0.92).split(',')[1];
  }, sources);
  return { name: 'demo-group-collage.jpg', mimeType: 'image/jpeg', buffer: Buffer.from(jpeg, 'base64') };
}

for (const viewport of [{ width: 390, height: 844 }, { width: 1280, height: 800 }]) {
  test.describe(`smart capture at ${viewport.width}x${viewport.height}`, () => {
    test.use({ viewport });

    test('routes single and group photos and persists editable hand counts after completion', async ({ app }) => {
      test.setTimeout(120_000);
      const round = await apiJSON(app.request, 'post', '/rounds', { data: { pond_id: 1 } });
      const path = `/rounds/${round.id}`;
      const badge = app.getByText('Auto-detect (single fish or group photo)', { exact: true });
      await openRoute(app, path, badge);
      const gallery = app.locator('#smart-gallery-input');
      await gallery.setInputFiles(demoPhotos.A);
      const fish = app.locator('.fish-card');
      await expect(fish.getByRole('heading', { name: 'Fish F01' })).toBeVisible({ timeout: 45_000 });
      const sideBPrompt = fish.getByText('1 fish detected — Add Side B (other side) photo', { exact: true });
      await expect(sideBPrompt).toBeVisible();
      await fish.locator('input[type="file"][id$="-B"]').setInputFiles(demoPhotos.B);
      await expect(fish.getByRole('img', { name: /side B/i })).toHaveAttribute('src', /\/annotated$/, { timeout: 45_000 });
      await expect(sideBPrompt).toHaveCount(0);
      await expect(fish.locator('.fish-result')).toContainText('Skin erosion');
      const merged = await apiJSON(app.request, 'get', path);
      expect(merged.fish[0].sides).toBe(2);

      const shot = await groupCollage(app);
      const [response] = await Promise.all([
        app.waitForResponse((item) => item.request().method() === 'POST' && item.url().endsWith(`${path}/capture`), {
          timeout: 45_000,
        }),
        gallery.setInputFiles(shot),
      ]);
      expect(response.status()).toBe(200);
      const capture = await response.json();
      expect(capture.detected_mode).toBe('batch');
      const batch = capture.batch;
      expect(batch.system_count).toBeGreaterThanOrEqual(2);
      const annotation = app.getByRole('img', { name: /^Batch photo 1:/ });
      await expect(annotation).toHaveAttribute('src', batch.annotated_url);
      await annotation.scrollIntoViewIfNeeded();
      await expect.poll(() => annotation.evaluate((image) => image.naturalWidth)).toBeGreaterThan(0);
      expect(batch).not.toHaveProperty('healthy_count');
      expect(batch.fish.every((f) => f.cls === 'Tilapia' && f.status === 'Counted')).toBe(true);
      await expect(app.getByText(`${batch.fish_count} tilapia counted`, { exact: true }).first()).toBeVisible();
      const listed = app.locator('.batch-fish li');
      await expect(listed).toHaveCount(batch.fish.length);
      for (const [i, f] of batch.fish.entries()) {
        await expect(listed.nth(i).locator('.batch-num')).toHaveText(`#${f.index}`);
        await expect(listed.nth(i)).toContainText(`${Math.round(f.seg_conf * 100)}%`);
      }
      await expect(app.getByRole('button', { name: /Delete fish/i })).toHaveCount(0);
      const hand = app.getByRole('spinbutton', { name: 'Hand count' });
      await hand.fill(String(batch.system_count));
      await hand.press('Enter');
      await expect(app.locator('.hand-count-saved')).toBeVisible();
      await expect(app.locator('.hand-count-diff')).toContainText('Diff: 0 (exact)');
      await expectAccessible(app);

      app.once('dialog', (dialog) => dialog.accept());
      await app.getByRole('button', { name: /^Finish/ }).click();
      await expect(app.getByRole('region', { name: 'Round result' })).toBeVisible();
      await expect(app.getByRole('heading', { name: 'Group photos (1)' })).toBeVisible();
      await expect(hand).toHaveValue(String(batch.system_count));
      const edited = batch.system_count + 1;
      await hand.fill(String(edited));
      await hand.press('Enter');
      await expect(app.locator('.hand-count-saved')).toBeVisible();
      await app.reload();
      await expect(hand).toHaveValue(String(edited));
      await expect(app.locator('.hand-count-diff')).toContainText('Diff: -1');
      await expectAccessible(app);

      const checks = app.getByRole('region', { name: 'Group photo hand count checks' });
      await openRoute(app, '/evaluation', checks);
      const row = checks.getByRole('row').filter({ has: app.locator(`a[href="${path}"]`) });
      await expect(row.getByRole('cell').nth(3)).toHaveText(String(batch.system_count));
      await expect(row.getByRole('cell').nth(4)).toHaveText(String(edited));
      await expect(row.getByRole('cell').nth(5)).toHaveText('-1');
    });
  });
}
