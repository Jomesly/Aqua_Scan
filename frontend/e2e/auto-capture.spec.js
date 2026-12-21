import { expect } from '@playwright/test';
import { fileURLToPath } from 'node:url';
import { apiJSON, expectAccessible, openRoute, test } from './fixtures.js';

const demo = (name) => fileURLToPath(new URL(`../../docs/demo-photos/${name}`, import.meta.url));
const singleHealthy = demo('fish5-no-defect-sideA.jpg');
const singleHealthyB = demo('fish5-no-defect-sideB.jpg');
const singleRedSores = demo('fish3-red-sores-sideA.jpg');
// Two side-by-side demo fish (fish5 + fish6): the real models route this photo to batch counting.
const twoFishGrid = fileURLToPath(new URL('./assets/auto-grid-2-fish.jpg', import.meta.url));

async function expectTouchTarget(target, name) {
  await expect(target).toBeVisible();
  const box = await target.boundingBox();
  expect(box, `${name} bounding box`).not.toBeNull();
  expect.soft(box.width, `${name} width`).toBeGreaterThanOrEqual(44);
  expect.soft(box.height, `${name} height`).toBeGreaterThanOrEqual(44);
}

async function expectCleanLayout(page) {
  const { scrollWidth, clientWidth } = await page.evaluate(() => ({
    scrollWidth: document.scrollingElement.scrollWidth,
    clientWidth: document.scrollingElement.clientWidth,
  }));
  expect.soft(scrollWidth, 'document scroll width').toBeLessThanOrEqual(clientWidth);
  await expectAccessible(page);
}

function forbidNativeDialogs(page) {
  page.on('dialog', async (dialog) => {
    await dialog.dismiss();
    throw new Error(`Unexpected native browser dialog: ${dialog.type()} "${dialog.message()}"`);
  });
}

async function newAutoRound(app) {
  const pond = await apiJSON(app.request, 'get', '/ponds/1').then(({ pond: seeded }) => seeded);
  const round = await apiJSON(app.request, 'post', '/rounds', { data: { pond_id: pond.id } });
  expect(round.capture_mode).toBe('auto');
  const capture = app.getByRole('region', { name: 'Take or choose photo' });
  await openRoute(app, `/rounds/${round.id}`, capture);
  return { pond, round, capture, detected: capture.locator('.auto-detected') };
}

for (const viewport of [{ width: 390, height: 844 }, { width: 1280, height: 800 }]) {
  test.describe(`automatic capture at ${viewport.width}x${viewport.height}`, () => {
    test.use({ viewport });

    test('New round has no Single/Batch toggle and starts an automatic round with touch targets', async ({ app }) => {
      forbidNativeDialogs(app);
      const start = app.getByRole('button', { name: 'Start scanning' });
      await openRoute(app, '/sample?pond=1', start);
      await expect(app.getByRole('radiogroup', { name: 'Capture mode' })).toHaveCount(0);
      await expect(app.getByRole('radio', { name: 'Single fish' })).toHaveCount(0);
      await expect(app.getByRole('radio', { name: 'Batch photo' })).toHaveCount(0);
      await expect(app.getByText('How will you photograph the fish?')).toHaveCount(0);
      await expect(app.getByText(/automatically screens a single fish for lesions or counts multiple tilapia/)).toBeVisible();
      await expectTouchTarget(start, 'Start scanning');
      await start.click();
      await expect(app).toHaveURL(/\/rounds\/(\d+)$/);
      const roundId = new URL(app.url()).pathname.split('/').pop();
      const region = app.getByRole('region', { name: 'Take or choose photo' });
      await expect(region).toBeVisible();
      await expect(region.locator('#auto-photo-input')).toHaveAttribute('capture', 'environment');
      await expect(region.locator('#auto-gallery-input')).toHaveAttribute('multiple', '');
      await expectTouchTarget(region.locator('label[for="auto-photo-input"]'), 'Take photo');
      await expectTouchTarget(region.locator('label[for="auto-gallery-input"]'), 'Choose from gallery');
      await expect(app.getByRole('button', { name: 'Add fish' })).toHaveCount(0);
      expect((await apiJSON(app.request, 'get', `/rounds/${roundId}`)).capture_mode).toBe('auto');
      await expectCleanLayout(app);
    });

    test('detects a single fish, switches to batch and back with one tap, and finishes via ConfirmSheet', async ({ app }) => {
      test.setTimeout(120_000);
      forbidNativeDialogs(app);
      const { round, capture, detected } = await newAutoRound(app);
      const takePhoto = capture.locator('label[for="auto-photo-input"]');
      const gallery = capture.locator('label[for="auto-gallery-input"]');
      await expect(takePhoto).toHaveText('Take photo');
      await expect(gallery).toHaveText('Choose from gallery');
      await expectTouchTarget(takePhoto, 'Take photo');
      await expectTouchTarget(gallery, 'Choose from gallery');
      await expect(app.getByRole('button', { name: /^Save & finish/ })).toBeDisabled();

      await capture.locator('#auto-photo-input').setInputFiles(singleHealthy);
      await expect(detected).toHaveText(/^Detected single fish: Healthy \d+%$/, { timeout: 60_000 });
      const fish = app.locator('.fish-card');
      await expect(fish).toHaveCount(1);
      await expect(fish.getByRole('heading', { name: 'Fish F01' })).toBeVisible();
      await expect(fish.getByRole('heading', { name: 'Healthy tilapia' })).toBeVisible();
      await expect(fish.getByRole('img', { name: /side A/i })).toHaveAttribute('src', /\/annotated$/);
      await expect(takePhoto).toHaveText('Take another photo');
      await expect(app.getByRole('button', { name: 'Add fish' })).toHaveCount(0);
      const toBatch = fish.getByRole('button', { name: 'Multiple fish? Count as batch' });
      await expectTouchTarget(toBatch, 'Multiple fish? Count as batch');
      await expectCleanLayout(app);

      // No Side B or manual measurements -> switches without ConfirmSheet.
      await toBatch.click();
      await expect(detected).toHaveText(/^Switched to batch photo: \d+ tilapia counted$/, { timeout: 60_000 });
      await expect(app.locator('.fish-card')).toHaveCount(0);
      const batchCard = app.locator('.batch-result');
      await expect(batchCard).toHaveCount(1);
      await expect(batchCard.locator('.batch-answer')).toHaveText(/^\d+ tilapia counted$/);
      await expect(batchCard.getByText(/^\d+\.\d{2} s$/)).toBeVisible();
      await expect(app.getByRole('region', { name: 'Round tilapia count' })).toContainText('Batch total:');
      const toSingle = batchCard.getByRole('button', { name: 'Only 1 fish? Check health' });
      await expectTouchTarget(toSingle, 'Only 1 fish? Check health');
      await expect(batchCard.getByRole('button', { name: 'Delete batch 1' })).toBeVisible();
      await expect(app.getByRole('main').getByText(/needs action|0 healthy|0 flagged/i)).toHaveCount(0);
      await expectCleanLayout(app);

      // No hand count -> switches back without ConfirmSheet.
      await toSingle.click();
      await expect(detected).toHaveText(/^Switched to single fish:.*Healthy/, { timeout: 60_000 });
      await expect(app.locator('.batch-result')).toHaveCount(0);
      await expect(app.locator('.fish-card')).toHaveCount(1);
      expect((await apiJSON(app.request, 'get', `/rounds/${round.id}`)).fish).toHaveLength(1);

      // ConfirmSheet cancel & Escape return focus before accepting Save & finish.
      const finishBtn = app.getByRole('button', { name: /^Save & finish/ });
      await finishBtn.click();
      const finishSheet = app.getByRole('dialog');
      await expect(finishSheet).toBeVisible();
      await expect(finishSheet).toHaveAttribute('aria-modal', 'true');
      await app.keyboard.press('Escape');
      await expect(finishSheet).toBeHidden();
      await expect(finishBtn).toBeFocused();

      await finishBtn.click();
      await expect(finishSheet).toBeVisible();
      await finishSheet.getByRole('button', { name: 'Keep scanning' }).click();
      await expect(finishSheet).toBeHidden();
      await expect(finishBtn).toBeFocused();

      await finishBtn.click();
      await expect(finishSheet).toBeVisible();
      await finishSheet.getByRole('button', { name: 'Save & finish' }).click();
      await expect(app.getByRole('heading', { name: 'Sampled fish' })).toBeVisible();
      const completed = await apiJSON(app.request, 'get', `/rounds/${round.id}`);
      expect([completed.status, completed.capture_mode]).toEqual(['completed', 'auto']);
      expect(completed.assessment.summary).toMatchObject({ single_fish_count: 1, tilapia_count: 0 });
    });

    test('detects multi-fish batch, persists hand counts through completion into Evaluation, and mixes single fish', async ({ app }) => {
      test.setTimeout(120_000);
      forbidNativeDialogs(app);
      const { round, pond, capture, detected } = await newAutoRound(app);
      await capture.locator('#auto-photo-input').setInputFiles(twoFishGrid);
      await expect(detected).toHaveText('Detected batch photo: 2 tilapia counted', { timeout: 60_000 });
      const batchCard = app.locator('.batch-result');
      await expect(batchCard).toHaveCount(1);
      const image = batchCard.getByRole('img', { name: 'Batch photo 1: 2 tilapia counted' });
      await expect(image).toHaveAttribute('src', /\/annotated$/);
      await image.scrollIntoViewIfNeeded();
      await expect.poll(() => image.evaluate((img) => img.naturalWidth)).toBeGreaterThan(0);
      await expect(batchCard.getByText(/^\d+\.\d{2} s$/)).toBeVisible();
      await expect(app.getByRole('region', { name: 'Round tilapia count' })).toContainText('Batch total: 2 tilapia counted');
      await expect(app.getByRole('button', { name: /^Save & finish/ })).toBeEnabled();
      await expect(app.getByRole('main').getByText(/needs action|0 healthy|0 flagged/i)).toHaveCount(0);

      // Hand count in draft round.
      const hand = batchCard.getByRole('spinbutton', { name: 'Hand count' });
      await hand.fill('2');
      await hand.press('Enter');
      await expect(batchCard.locator('.hand-count-saved')).toBeVisible();
      await expect(batchCard.locator('.hand-count-diff')).toContainText('Diff: 0 (exact)');
      await expectCleanLayout(app);

      // Mix in a single fish via gallery input.
      await capture.locator('#auto-gallery-input').setInputFiles(singleRedSores);
      await expect(detected).toHaveText(/^Detected single fish: Red sores \d+%$/, { timeout: 60_000 });
      await expect(app.locator('.batch-result')).toHaveCount(1);
      await expect(app.locator('.fish-card')).toHaveCount(1);
      await expect(app.getByRole('region', { name: 'Round tilapia count' })).toContainText('Batch total: 2 tilapia counted');

      await app.getByRole('button', { name: /^Save & finish/ }).click();
      const sheet = app.getByRole('dialog');
      await expect(sheet).toBeVisible();
      await expect(sheet).toContainText(/1 single fish\) and batch count \(2 tilapia counted\)/);
      await sheet.getByRole('button', { name: 'Save & finish' }).click();
      const batchRegion = app.getByRole('region', { name: 'Batch photos' });
      await expect(batchRegion).toBeVisible();
      const completed = await apiJSON(app.request, 'get', `/rounds/${round.id}`);
      expect(completed.status).toBe('completed');
      expect(completed.assessment.summary).toMatchObject({ n_fish: 3, single_fish_count: 1, tilapia_count: 2 });

      // Hand count remains editable after completion and persists across reload and into Evaluation.
      const completedHand = batchRegion.getByRole('spinbutton', { name: 'Hand count' });
      await expect(completedHand).toHaveValue('2');
      await completedHand.fill('3');
      await completedHand.press('Enter');
      await expect(batchRegion.locator('.hand-count-saved')).toBeVisible();
      await app.reload();
      await expect(batchRegion.getByRole('spinbutton', { name: 'Hand count' })).toHaveValue('3');
      await expect(batchRegion.locator('.hand-count-diff')).toContainText('Diff: -1');
      await expectCleanLayout(app);

      const checks = app.getByRole('region', { name: 'Group photo hand count checks' });
      await openRoute(app, '/evaluation', checks);
      const row = checks.getByRole('row').filter({ has: app.locator(`a[href="/rounds/${round.id}"]`) });
      await expect(row.getByRole('cell').nth(3)).toHaveText('2');
      await expect(row.getByRole('cell').nth(4)).toHaveText('3');
      await expect(row.getByRole('cell').nth(5)).toHaveText('-1');

      await openRoute(app, `/ponds/${pond.id}`, app.getByRole('heading', { name: pond.name, exact: true }));
      await expect(app.getByText('2 tilapia counted').first()).toBeVisible();
    });

    test('ConfirmSheet protects Side B / manual data and hand counts on switch with Escape, Cancel, focus return and accept', async ({ app }) => {
      test.setTimeout(120_000);
      forbidNativeDialogs(app);
      const { capture, detected } = await newAutoRound(app);

      // Single fish with Side B -> ConfirmSheet warns before switching to batch.
      await capture.locator('#auto-photo-input').setInputFiles(singleHealthy);
      await expect(detected).toHaveText(/^Detected single fish: Healthy \d+%$/, { timeout: 60_000 });
      const fish = app.locator('.fish-card');
      await fish.locator('input[type="file"][id$="-B"]').setInputFiles(singleHealthyB);
      await expect(fish.getByRole('img', { name: /side B/i })).toHaveAttribute('src', /\/annotated$/, { timeout: 60_000 });

      const toBatch = fish.getByRole('button', { name: 'Multiple fish? Count as batch' });
      await toBatch.click();
      const sheet = app.getByRole('dialog');
      await expect(sheet).toBeVisible();
      await expect(sheet).toContainText(/Side B photo and manual measurements will be removed/);
      // Danger sheet starts focus on Cancel.
      await expect(sheet.getByRole('button', { name: 'Cancel' })).toBeFocused();
      await app.keyboard.press('Escape');
      await expect(sheet).toBeHidden();
      await expect(toBatch).toBeFocused();
      await expect(app.locator('.fish-card')).toHaveCount(1);

      await toBatch.click();
      await expect(sheet).toBeVisible();
      await sheet.getByRole('button', { name: 'Cancel' }).click();
      await expect(sheet).toBeHidden();
      await expect(toBatch).toBeFocused();
      await expect(app.locator('.fish-card')).toHaveCount(1);

      await toBatch.click();
      await expect(sheet).toBeVisible();
      await sheet.getByRole('button', { name: 'Count as batch' }).click();
      await expect(detected).toHaveText(/^Switched to batch photo: \d+ tilapia counted$/, { timeout: 60_000 });
      await expect(app.locator('.fish-card')).toHaveCount(0);

      // Batch with hand count -> ConfirmSheet warns before switching to single.
      const batchCard = app.locator('.batch-result');
      const hand = batchCard.getByRole('spinbutton', { name: 'Hand count' });
      await hand.fill('4');
      await hand.press('Enter');
      await expect(batchCard.locator('.hand-count-saved')).toBeVisible();

      const toSingle = batchCard.getByRole('button', { name: 'Only 1 fish? Check health' });
      await toSingle.click();
      await expect(sheet).toBeVisible();
      await expect(sheet).toContainText(/hand count \(4\) will be removed/);
      await expect(sheet.getByRole('button', { name: 'Cancel' })).toBeFocused();
      await app.keyboard.press('Escape');
      await expect(sheet).toBeHidden();
      await expect(toSingle).toBeFocused();
      await expect(app.locator('.batch-result')).toHaveCount(1);

      await toSingle.click();
      await expect(sheet).toBeVisible();
      await sheet.getByRole('button', { name: 'Check as one fish' }).click();
      await expect(detected).toHaveText(/^Switched to single fish:/, { timeout: 60_000 });
      await expect(app.locator('.batch-result')).toHaveCount(0);
      await expect(app.locator('.fish-card')).toHaveCount(1);
    });
  });
}

test('gallery multiple selection uploads files sequentially one at a time', async ({ app }) => {
  test.setTimeout(120_000);
  await app.setViewportSize({ width: 390, height: 844 });
  const { round, capture } = await newAutoRound(app);

  let inFlight = 0;
  let maxConcurrent = 0;
  let totalUploads = 0;
  app.on('request', (req) => {
    if (req.method() === 'POST' && req.url().endsWith(`/api/rounds/${round.id}/auto-photo`)) {
      inFlight += 1;
      totalUploads += 1;
      maxConcurrent = Math.max(maxConcurrent, inFlight);
    }
  });
  app.on('requestfinished', (req) => {
    if (req.method() === 'POST' && req.url().endsWith(`/api/rounds/${round.id}/auto-photo`)) {
      inFlight = Math.max(0, inFlight - 1);
    }
  });

  await capture.locator('#auto-gallery-input').setInputFiles([singleHealthy, twoFishGrid]);
  await expect(app.locator('.fish-card')).toHaveCount(1, { timeout: 60_000 });
  await expect(app.locator('.batch-result')).toHaveCount(1, { timeout: 60_000 });
  expect(totalUploads).toBe(2);
  expect(maxConcurrent).toBe(1);
});

test('legacy single and batch rounds keep their fixed capture UI and reject auto uploads', async ({ app }) => {
  for (const [capture_mode, region, absent] of [['single', null, 'Take or choose photo'], ['batch', 'Batch capture', 'Take or choose photo']]) {
    const round = await apiJSON(app.request, 'post', '/rounds', { data: { pond_id: 1, capture_mode } });
    expect(round.capture_mode).toBe(capture_mode);
    await openRoute(app, `/rounds/${round.id}`, region ? app.getByRole('region', { name: region }) : app.getByRole('button', { name: 'Add fish' }));
    await expect(app.getByRole('region', { name: absent })).toHaveCount(0);
    const response = await app.request.post(`/api/rounds/${round.id}/auto-photo`, {
      multipart: { file: { name: 'fish.jpg', mimeType: 'image/jpeg', buffer: Buffer.from([0xff, 0xd8, 0xff, 0xd9]) } },
    });
    expect(response.status()).toBe(400);
    expect((await response.json()).detail).toMatch(/fixed capture mode/);
  }
});

test('Settings groups, Landing, Login and reduced motion meet touch-target and accessibility standards', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.emulateMedia({ reducedMotion: 'reduce' });

  // Landing page with reduced motion
  await openRoute(page, '/welcome', page.getByRole('heading', { level: 1 }));
  await expectTouchTarget(page.getByRole('link', { name: 'Try the live demo' }).first(), 'Landing CTA');
  await expectCleanLayout(page);

  // Login page with reduced motion
  const submit = page.getByRole('button', { name: 'Log in' });
  await openRoute(page, '/login', submit);
  await expectTouchTarget(submit, 'Login button');
  await expectTouchTarget(page.getByRole('button', { name: 'Show password' }), 'Password toggle');
  await expectCleanLayout(page);

  // Settings groups + touch targets
  await page.getByRole('button', { name: 'Operator' }).click();
  await submit.click();
  await expect(page).toHaveURL(/\/$/);
  const nav = page.getByRole('navigation', { name: 'Settings sections' });
  await openRoute(page, '/settings', nav);
  await expect(nav.getByRole('heading', { name: 'General & everyday' })).toBeVisible();
  await expect(nav.getByRole('heading', { name: 'Advanced & thesis tools' })).toBeVisible();
  await expect(nav.getByText(/App updates/i)).toHaveCount(0);
  for (const link of await nav.getByRole('link').all()) {
    await expectTouchTarget(link, await link.innerText());
  }
  await expectCleanLayout(page);
});

function boxesIntersect(a, b) {
  return a.x < b.x + b.width && b.x < a.x + a.width && a.y < b.y + b.height && b.y < a.y + a.height;
}

for (const viewport of [{ width: 1280, height: 800 }, { width: 390, height: 844 }]) {
  test(`draft with photos clears save bar at scrollY 0 and sticky bar clears Scan bubble at ${viewport.width}x${viewport.height}`, async ({ app }) => {
    test.setTimeout(90_000);
    await app.setViewportSize(viewport);
    const { capture, detected } = await newAutoRound(app);
    await capture.locator('#auto-photo-input').setInputFiles(singleHealthy);
    await expect(detected).toHaveText(/^Detected single fish: Healthy \d+%$/, { timeout: 60_000 });

    await app.evaluate(() => window.scrollTo(0, 0));
    await expect(capture).toHaveClass(/has-items/);
    const takeBtn = capture.locator('label[for="auto-photo-input"]');
    const galleryBtn = capture.locator('label[for="auto-gallery-input"]');
    const saveBar = app.locator('.capture-bar');
    const takeBox = await takeBtn.boundingBox();
    const galleryBox = await galleryBtn.boundingBox();
    const saveBox = await saveBar.boundingBox();
    expect(takeBox && galleryBox && saveBox).toBeTruthy();

    expect(
      boxesIntersect(takeBox, saveBox),
      `Take another photo ${JSON.stringify(takeBox)} intersects Save bar ${JSON.stringify(saveBox)}`,
    ).toBe(false);
    expect(
      boxesIntersect(galleryBox, saveBox),
      `Choose from gallery ${JSON.stringify(galleryBox)} intersects Save bar ${JSON.stringify(saveBox)}`,
    ).toBe(false);

    if (viewport.width < 1024) {
      const scanBubble = app.locator('.bottomnav .nav-scan-bubble');
      const bubbleBox = await scanBubble.boundingBox();
      expect(bubbleBox).not.toBeNull();
      // Include the 4px surface ring around the Scan bubble.
      const bubbleWithRing = {
        x: bubbleBox.x - 4,
        y: bubbleBox.y - 4,
        width: bubbleBox.width + 8,
        height: bubbleBox.height + 8,
      };
      expect(
        boxesIntersect(saveBox, bubbleWithRing),
        `Save bar ${JSON.stringify(saveBox)} intersects Scan bubble (with 4px ring) ${JSON.stringify(bubbleWithRing)}`,
      ).toBe(false);
    }
  });
}

test('Home resumes the newest unfinished draft from current_round when two ponds have drafts', async ({ app }) => {
  await app.setViewportSize({ width: 390, height: 844 });
  const live = await apiJSON(app.request, 'get', '/dashboard');
  expect(live.ponds.length).toBeGreaterThanOrEqual(2);
  const [pondA, pondB] = live.ponds;
  const patched = {
    ...live,
    ponds: [
      { ...pondA, drafts: [901] },
      { ...pondB, drafts: [902] },
      ...live.ponds.slice(2),
    ],
    current_round: {
      id: 902,
      pond_id: pondB.pond.id,
      pond_name: pondB.pond.name,
      sampled_at: '2026-12-22',
      status: 'draft',
      capture_mode: 'auto',
      n_fish: 1,
      n_batches: 0,
      health: 'In progress',
      readiness: 'In progress',
    },
  };
  await app.route('**/api/dashboard', (route) => route.fulfill({ json: patched }));
  const resume = app.getByRole('link', { name: new RegExp(`Continue unfinished scan.*${pondB.pond.name.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')}`) });
  await openRoute(app, '/', resume);
  await expect(resume).toHaveAttribute('href', '/rounds/902');
});
