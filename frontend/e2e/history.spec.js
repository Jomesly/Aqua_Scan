import { expect } from '@playwright/test';
import { expectAccessible, openRoute, test } from './fixtures.js';

for (const viewport of [{ width: 390, height: 844 }, { width: 1280, height: 800 }]) {
  test.describe(`round history at ${viewport.width}x${viewport.height}`, () => {
    test.use({ viewport });

    test('home shows the open farm summary and links to filterable round history', async ({ app }) => {
      const resume = app.getByRole('link', { name: 'Continue round' });
      await openRoute(app, '/', resume);
      await expect(app.locator('details.farm-summary[open]').getByText('Ponds monitored')).toBeVisible();
      await expect(app.getByText('Current sampling round · Draft')).toBeVisible();
      const draft = await resume.getAttribute('href');
      const recent = app.getByRole('list', { name: 'Recent sampling rounds' });
      await expect(recent.locator(`a[href="${draft}"]`)).toBeVisible();
      await expectAccessible(app);

      await app.getByRole('link', { name: 'View all history' }).click();
      await expect(app).toHaveURL('/history');
      await expect(app.getByRole('heading', { name: 'Sampling rounds' })).toBeVisible();
      const main = app.getByRole('main');
      const completed = main.locator(`a[href="${process.env.TILAPIERS_E2E_COMPLETED}"]:visible`);
      const draftLink = main.locator(`a[href="${draft}"]:visible`);
      const filter = main.getByRole('radiogroup', { name: 'Filter rounds by status' });
      await expect(filter.getByRole('radio', { name: 'All' })).toBeChecked();
      await expect(completed).toBeVisible();
      await expect(draftLink).toBeVisible();

      await filter.getByText('Drafts', { exact: true }).click();
      await expect(draftLink).toBeVisible();
      await expect(completed).toHaveCount(0);
      await filter.getByText('Completed', { exact: true }).click();
      await expect(completed).toBeVisible();
      await expect(draftLink).toHaveCount(0);
      await expectAccessible(app);
      await completed.click();
      await expect(app).toHaveURL(process.env.TILAPIERS_E2E_COMPLETED);
      await expect(app.getByRole('region', { name: 'Round result' })).toBeVisible();
    });
  });
}
