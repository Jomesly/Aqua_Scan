import { expect } from '@playwright/test';
import { apiJSON, demoPhotos, displayMatrix, openRoute, setTheme, test } from './fixtures.js';

test.use({ viewport: { width: 390, height: 844 } });

async function boxOf(locator) {
  await expect(locator).toBeVisible();
  const box = await locator.boundingBox();
  expect(box).not.toBeNull();
  return box;
}

function overlaps(a, b) {
  return a.x < b.x + b.width && b.x < a.x + a.width && a.y < b.y + b.height && b.y < a.y + a.height;
}

async function openDraft(page) {
  const fish = page.locator('.fish-card');
  await openRoute(page, process.env.TILAPIERS_E2E_DRAFT, fish);
  return fish;
}

test('the round action bar is one row and clears the photo tiles', async ({ app }) => {
  const fish = await openDraft(app);
  await fish.evaluate((el) => el.scrollIntoView({ block: 'start', behavior: 'instant' }));
  const bar = app.locator('.capture-bar');
  const barBox = await boxOf(bar);
  const add = await boxOf(bar.getByRole('button', { name: 'Add fish' }));
  const finish = await boxOf(bar.getByRole('button', { name: /^Save & finish/ }));
  const more = await boxOf(bar.getByRole('button', { name: 'More round actions' }));
  expect.soft(barBox.height, 'sticky action bar height').toBeLessThan(80);
  expect.soft(Math.abs(add.y + add.height / 2 - (finish.y + finish.height / 2)), 'Add and Finish centers').toBeLessThanOrEqual(1);
  expect.soft(Math.abs(add.y + add.height / 2 - (more.y + more.height / 2)), 'Add and menu centers').toBeLessThanOrEqual(1);
  const tiles = fish.locator('.photo-drop');
  await expect(tiles).toHaveCount(2);
  for (const [index, tile] of (await tiles.all()).entries()) {
    await expect(tile).toBeInViewport();
    expect.soft(overlaps(barBox, await boxOf(tile)), `bar overlaps Side ${index ? 'B' : 'A'}`).toBe(false);
  }
});

test('focused manual measurement inputs clear the action bar and bottom nav', async ({ app }) => {
  const fish = await openDraft(app);
  await fish.getByText('Add weight & length (optional)', { exact: true }).click();
  for (const name of ['Scale weight (g)', 'Ruler total length (cm)']) {
    const input = fish.getByRole('spinbutton', { name });
    await input.focus();
    await expect(input).toBeFocused();
    await expect(input).toBeInViewport({ ratio: 1 });
    const inputBox = await boxOf(input);
    expect.soft(overlaps(inputBox, await boxOf(app.locator('.capture-bar'))), `${name} under action bar`).toBe(false);
    expect.soft(overlaps(inputBox, await boxOf(app.locator('.bottomnav'))), `${name} under bottom nav`).toBe(false);
  }
});

for (const dismissal of ['Escape', 'outside click']) {
  test(`round ActionMenu returns focus after ${dismissal}`, async ({ app }) => {
    await openDraft(app);
    const trigger = app.getByRole('button', { name: 'More round actions' });
    const item = app.getByRole('menuitem', { name: 'Discard draft round' });
    await trigger.click();
    await expect(item).toBeFocused();
    if (dismissal === 'Escape') {
      await app.keyboard.press('Escape');
    } else {
      // An inert title gives focus return a meaningful check without focus competition.
      await app.locator('.topbar-title').click();
    }
    await expect(item).toBeHidden();
    await expect(trigger).toHaveAttribute('aria-expanded', 'false');
    await expect(trigger).toBeFocused();
  });
}

test('the account sheet exposes only Profile and Log out, theme toggle lives in top bar, and Escape returns focus', async ({ app }) => {
  const trigger = app.getByRole('button', { name: /^Account:/ });
  await openRoute(app, '/', trigger);
  await expect(app.locator('.topbar').getByRole('button', { name: /^Switch to (light|dark) theme$/ })).toBeVisible();
  await trigger.click();
  const menu = app.getByRole('menu', { name: /^Account:/ });
  await expect(menu.getByRole('menuitem')).toHaveCount(2);
  await expect(menu.getByRole('menuitem', { name: 'Profile', exact: true })).toBeVisible();
  await expect(menu.getByRole('menuitem', { name: 'Log out', exact: true })).toBeVisible();
  await expect(menu.getByRole('menuitem', { name: /theme/i })).toHaveCount(0);
  await expect(app.getByRole('note').filter({ hasText: 'Example data is loaded' })).toBeVisible();
  await app.keyboard.press('Escape');
  await expect(menu).toBeHidden();
  await expect(trigger).toBeFocused();
});

test('scan setup keeps Start scanning above closed optional details', async ({ app }) => {
  const start = app.getByRole('button', { name: 'Start scanning' });
  await openRoute(app, '/sample', start);
  await expect(start).toBeInViewport({ ratio: 1 });
  expect(await app.evaluate(() => scrollY)).toBe(0);
  const details = app.locator('details.round-details');
  await expect(details).toHaveJSProperty('open', false);
  const summary = details.locator('summary');
  await expect(summary).toContainText('Days since stocking not set');
  await expect(summary).toContainText('Fish in pond not set');
  for (const label of ['Date', 'Days since stocking', 'Estimated fish in pond', 'Notes (optional)']) {
    await expect(details.getByLabel(label, { exact: true })).toHaveCount(1);
    await expect(details.getByLabel(label, { exact: true })).toBeHidden();
  }
  await expect(details.locator('[role="radiogroup"][aria-label="Lighting"]')).toHaveCount(1);
  await expect(details.locator('[role="radiogroup"][aria-label="Lighting"]')).toBeHidden();
  await summary.click();
  await expect(details.getByLabel('Days since stocking', { exact: true })).toHaveValue('');
  await expect(details.getByLabel('Estimated fish in pond', { exact: true })).toHaveValue('');
});

test('settings groups its sections without App updates and the Help pages back link returns to the list', async ({ app }) => {
  const index = app.getByRole('navigation', { name: 'Settings sections' });
  await openRoute(app, '/settings', index);
  const general = index.getByRole('list', { name: 'General & everyday' });
  const advanced = index.getByRole('list', { name: 'Advanced & thesis tools' });
  await expect(general).toBeVisible();
  await expect(advanced).toBeVisible();
  await expect(general.getByRole('listitem')).toHaveCount(4);
  for (const label of ['Backup & restore', 'Help pages', 'Profile']) {
    await expect(general.getByRole('link', { name: label })).toBeVisible();
  }
  await expect(general.getByText('Light or dark screen', { exact: true })).toBeVisible();
  await expect(advanced.getByRole('listitem')).toHaveCount(3);
  for (const label of ['Results & accuracy', 'Detection cutoffs', 'Weight model']) {
    await expect(advanced.getByRole('link', { name: label })).toBeVisible();
  }
  await expect(index.getByText(/App updates/i)).toHaveCount(0);

  await openRoute(app, '/settings?tab=content', app.getByRole('heading', { name: 'Edit help pages' }));
  await expect(app.getByRole('textbox', { name: 'Content', exact: true })).toBeVisible();
  await app.getByRole('main').getByRole('link', { name: 'Settings', exact: true }).click();
  await expect(app).toHaveURL(/\/settings$/);
  await expect(index).toBeVisible();
});

test('non-demo Ponds has one empty-state CTA and a usable menu for a long name', async ({ page }) => {
  const origin = process.env.TILAPIERS_E2E_NON_DEMO;
  const system = await apiJSON(page.request, 'get', '/system', { origin });
  expect(system.demo).toBe(false);
  const demo = await apiJSON(page.request, 'get', '/system');
  await apiJSON(page.request, 'post', '/auth/login', {
    origin, data: { username: demo.demo_accounts[0].username, password: process.env.TILAPIERS_E2E_NON_DEMO_PASSWORD },
  });
  const heading = page.getByRole('heading', { name: 'Your ponds' });
  await openRoute(page, `${origin}/ponds`, heading);
  await expect(page.getByText('No ponds yet', { exact: true })).toBeVisible();
  const addPond = page.getByRole('button', { name: /^Add (?:your first )?pond$/ });
  await expect(addPond).toHaveCount(1);
  await expect.soft(addPond).toHaveAccessibleName('Add pond');
  const account = page.getByRole('button', { name: /^Account:/ });
  await expect(account).not.toHaveAccessibleName(/demo mode/i);
  await account.click();
  await expect(page.getByRole('menu', { name: /^Account:/ })).toBeVisible();
  await expect(page.getByText('Demo mode.', { exact: true })).toHaveCount(0);
  await page.keyboard.press('Escape');

  const name = 'PondWithAnUnbrokenNameLongEnoughToChallengeTheMobileOverflowBehavior1234';
  await addPond.click();
  await page.getByRole('textbox', { name: 'Pond name' }).fill(name);
  await page.getByRole('button', { name: /^Save/ }).click();
  await expect(page.getByRole('link', { name })).toBeVisible();
  const overflow = await page.evaluate(() => document.documentElement.scrollWidth > document.documentElement.clientWidth);
  expect.soft(overflow, 'long pond name causes document overflow').toBe(false);
  const more = page.getByRole('button', { name: `More for ${name}` });
  await expect(more).toBeInViewport({ ratio: 1 });
  await more.click();
  await expect(page.getByRole('menuitem', { name: 'Edit' })).toBeInViewport({ ratio: 1 });
  await expect(page.getByRole('menuitem', { name: 'Archive' })).toBeInViewport({ ratio: 1 });
});

test('the seeded draft has a screened side and an empty side', async ({ app }) => {
  const fish = await openDraft(app);
  await expect(fish.getByText('Side A: retake needed.')).toHaveCount(0);
  await expect(fish.getByRole('img', { name: /side A/ })).toHaveAttribute('src', /\/annotated$/);
  await expect(fish.getByText('Side B', { exact: true })).toBeVisible();
});

for (const { viewport, theme } of displayMatrix) {
  test.describe(`${viewport.width}x${viewport.height} ${theme} capture`, () => {
    test.use({ viewport, colorScheme: theme });

    test('screens both real photos and displays manual weight, length and K after blur', async ({ app }) => {
      await setTheme(app.context(), theme);
      const start = app.getByRole('button', { name: 'Start scanning' });
      await openRoute(app, '/sample', start);
      await expect(app.locator('html')).toHaveAttribute('data-theme', theme);
      await expect(app.getByRole('radiogroup', { name: 'Capture mode' })).toHaveCount(0);
      await app.locator('.pond-pick label').filter({ hasText: 'Pond 1' }).click();
      await start.click();
      await expect(app).toHaveURL(/\/rounds\/\d+$/);
      await expect(app.getByRole('region', { name: 'Take or choose photo' })).toBeVisible();
      await app.locator('#auto-gallery-input').setInputFiles(demoPhotos.A);
      const fish = app.locator('.fish-card');
      await expect(fish.getByRole('heading', { name: 'Fish F01' })).toBeVisible({ timeout: 30_000 });

      const announcement = app.locator('main [role="status"][aria-live="polite"]');
      await fish.locator('input[type="file"][id$="-B"]').setInputFiles(demoPhotos.B);
      await expect(announcement).toContainText(/side B screened: Skin erosion \d+%\./i, { timeout: 30_000 });
      for (const side of ['A', 'B']) {
        const photo = fish.getByRole('img', { name: new RegExp(`side ${side}`, 'i') });
        await expect(photo).toBeVisible();
        await expect(photo).toHaveAttribute('src', /\/annotated$/);
        await photo.scrollIntoViewIfNeeded();
        await expect.poll(() => photo.evaluate((img) => img.naturalWidth)).toBeGreaterThan(0);
      }

      const result = fish.locator('.fish-result');
      await expect(result).toBeVisible();
      await expect(result.getByRole('heading', { name: 'Skin erosion found' })).toBeVisible();
      await expect(result.locator('.verdict-sure-label')).toHaveText(/^How sure: \d+%$/);
      await result.locator('details.tech-details summary').click();
      await expect(result.locator('.badge').filter({ hasText: 'Skin erosion' }).locator('.badge-suffix')).toHaveText(/^\d+%$/);
      await expect(result.locator('.badge').filter({ hasText: 'Needs action' })).toBeVisible();
      await expect(result.getByText('1 of 2 photos')).toHaveCount(0);
      await expect(result.locator('.measure')).toHaveCount(0);
      await expect(fish.getByText(/retake needed/i)).toHaveCount(0);

      await fish.getByText('Add weight & length (optional)', { exact: true }).click();
      const weight = fish.getByRole('spinbutton', { name: 'Scale weight (g)' });
      const length = fish.getByRole('spinbutton', { name: 'Ruler total length (cm)' });
      await expect(weight).toHaveValue('');
      await expect(length).toHaveValue('');
      await weight.fill('120');
      await weight.blur();
      await expect(result.locator('.measure')).toContainText('120 g');
      await length.fill('20');
      await length.blur();
      for (const [name, value] of [['Length', '20.0 cm'], ['Weight', '120 g'], ['K', '1.50']]) {
        const row = result.locator('.measure > div').filter({ has: app.getByText(name, { exact: true }) });
        await expect(row.locator('dd')).toHaveText(value);
      }
    });
  });
}
