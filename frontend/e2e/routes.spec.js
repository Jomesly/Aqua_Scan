import { expect, test } from '@playwright/test';
import { displayMatrix, expectAccessible, loginDemo, openRoute, setTheme } from './fixtures.js';

const routes = [
  { label: 'Landing', path: () => '/welcome', public: true, ready: (page) => page.getByRole('heading', { level: 1 }) },
  { label: 'Login', path: () => '/login', public: true, ready: (page) => page.getByRole('button', { name: 'Operator' }) },
  { label: 'Home', path: () => '/', ready: (page) => page.getByRole('link', { name: 'Start scan', exact: true }) },
  { label: 'Ponds', path: () => '/ponds', ready: (page) => page.getByRole('heading', { name: 'Your ponds' }) },
  { label: 'Pond', path: () => '/ponds/1', ready: (page) => page.getByRole('link', { name: 'Start scan for this pond' }) },
  { label: 'New round (single)', path: () => '/sample', mode: 'Single fish', ready: (page) => page.getByRole('button', { name: 'Start round' }) },
  { label: 'New round (batch)', path: () => '/sample', mode: 'Batch photo', ready: (page) => page.getByRole('button', { name: 'Start round' }) },
  { label: 'Round (single)', path: () => process.env.TILAPIERS_E2E_DRAFT, ready: (page) => page.getByRole('heading', { name: 'Fish F01' }) },
  { label: 'Round (batch)', path: () => process.env.TILAPIERS_E2E_BATCH_DRAFT, ready: (page) => page.getByRole('region', { name: 'Batch capture' }) },
  { label: 'Round (completed)', path: () => process.env.TILAPIERS_E2E_COMPLETED, ready: (page) => page.getByRole('region', { name: 'Round result' }) },
  { label: 'Settings', path: () => '/settings', ready: (page) => page.getByRole('navigation', { name: 'Settings sections' }) },
  { label: 'Evaluation', path: () => '/evaluation', ready: (page) => page.getByRole('heading', { name: /How well does Tilapiers agree/ }) },
  { label: 'Profile', path: () => '/profile', ready: (page) => page.getByRole('textbox', { name: /name/i }) },
];

for (const { viewport, theme } of displayMatrix) {
  test.describe(`${viewport.width}x${viewport.height} ${theme}`, () => {
    test.use({ viewport, colorScheme: theme });
    for (const route of routes) {
      test(`${route.label} fits the viewport and passes accessibility checks`, async ({ page }) => {
        if (!route.public) await loginDemo(page.request);
        await setTheme(page.context(), theme);
        await openRoute(page, route.path(), route.ready(page));
        await expect(page.locator('html')).toHaveAttribute('data-theme', theme);
        if (route.mode) {
          const group = page.getByRole('radiogroup', { name: 'Capture mode' });
          if (route.mode === 'Batch photo') await group.getByText(route.mode, { exact: true }).click();
          await expect(group.getByRole('radio', { name: route.mode })).toBeChecked();
        }
        const { scrollWidth, clientWidth } = await page.evaluate(() => ({
          scrollWidth: document.documentElement.scrollWidth, clientWidth: document.documentElement.clientWidth,
        }));
        expect.soft(scrollWidth, 'document scroll width').toBeLessThanOrEqual(clientWidth);
        await expectAccessible(page);
      });
    }
  });
}

test('protected routes require login and retired routes redirect', async ({ page }) => {
  await page.goto('/settings');
  await expect(page).toHaveURL(/\/login\?next=/);
  await loginDemo(page.request);
  await page.goto('/review');
  await expect(page).toHaveURL('/');
  await page.goto('/maintenance');
  await expect(page).toHaveURL('/settings');
});

test('existing help routes and the Settings panels remain reachable', async ({ page }) => {
  await loginDemo(page.request);
  await openRoute(page, '/faqs', page.getByRole('heading', { name: 'Frequently asked questions' }));
  await openRoute(page, '/about', page.getByRole('heading', { name: 'About Tilapiers' }));
  await openRoute(page, '/settings?tab=cutoffs', page.getByRole('button', { name: 'Save cutoffs' }));
  await openRoute(page, '/settings?tab=weight', page.getByRole('button', { name: 'Fit weight model' }));
  await openRoute(page, '/settings?tab=backup', page.getByLabel('Backup file'));
  await openRoute(page, '/settings?tab=content', page.getByRole('heading', { name: 'Edit help pages' }));
  await openRoute(page, '/no-such-route', page.getByText('Page not found', { exact: true }));
});
