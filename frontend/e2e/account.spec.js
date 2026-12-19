import { expect } from '@playwright/test';
import { apiJSON, demoURL, openRoute, test } from './fixtures.js';

async function checkPasswordToggle(field) {
  const input = field.locator('input');
  const show = field.getByRole('button', { name: 'Show password' });
  const hide = field.getByRole('button', { name: 'Hide password' });
  await input.fill('test-only-value');
  await expect(input).toHaveAttribute('type', 'password');
  await expect(show).toHaveAttribute('aria-pressed', 'false');
  await show.click();
  await expect(input).toHaveAttribute('type', 'text');
  await expect(hide).toHaveAttribute('aria-pressed', 'true');
  await hide.click();
  await expect(input).toHaveAttribute('type', 'password');
  await expect(show).toHaveAttribute('aria-pressed', 'false');
  await expect(input).toHaveValue('test-only-value');
}

test('login toggles password visibility and validates empty fields', async ({ page }) => {
  const submit = page.getByRole('button', { name: 'Log in' });
  await openRoute(page, '/login', submit);
  await submit.click();
  const username = page.getByLabel('Username', { exact: true });
  const password = page.getByLabel('Password', { exact: true });
  await expect(page.getByText('Enter your username.')).toBeVisible();
  await expect(page.getByText('Enter your password.')).toBeVisible();
  await expect(username).toBeFocused();
  await expect(username).toHaveAttribute('aria-invalid', 'true');
  await expect(password).toHaveAttribute('aria-invalid', 'true');
  await checkPasswordToggle(page.locator('.pw-field'));
  await expect(page.getByText('Enter your password.')).toHaveCount(0);
});

test('profile password fields toggle independently and sign out ends the session', async ({ page }) => {
  const origin = process.env.TILAPIERS_E2E_PROFILE;
  await apiJSON(page.request, 'post', '/auth/login', {
    origin, data: { username: 'operator', password: process.env.TILAPIERS_E2E_NON_DEMO_PASSWORD },
  });
  const signOut = page.getByRole('button', { name: 'Sign out' });
  await openRoute(page, `${origin}/profile`, signOut);
  await page.locator('summary').filter({ hasText: 'Change password' }).click();
  const fields = page.locator('.pw-field');
  await expect(fields).toHaveCount(3);
  for (const field of await fields.all()) {
    await checkPasswordToggle(field);
    await expect(fields.locator('input[type="password"]')).toHaveCount(3);
  }
  await signOut.click();
  await expect(page).toHaveURL(`${origin}/login`);
  expect((await page.request.get(`${origin}/api/auth/me`)).status()).toBe(401);
});

for (const [label, next] of [
  ['a protocol-relative URL', '//evil.example'],
  ['a backslash host', '/\\evil.example'],
  ['an absolute URL', 'https://evil.example/'],
  ['the login page itself', '/login'],
]) {
  test(`login ignores ${label} as the next destination`, async ({ app }) => {
    await app.goto(`/login?next=${encodeURIComponent(next)}`);
    await expect(app).toHaveURL(`${demoURL}/`);
    expect(new URL(app.url()).origin).toBe(demoURL);
  });
}

test('login keeps a same-site next destination', async ({ app }) => {
  await app.goto(`/login?next=${encodeURIComponent('/ponds')}`);
  await expect(app).toHaveURL(`${demoURL}/ponds`);
});
