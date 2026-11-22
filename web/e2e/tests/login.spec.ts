import { expect, test } from '@playwright/test';

test('guests can use the TLS workbench without a sign-in link', async ({ page }) => {
  const optionsRequest = page.waitForRequest('**/api/pqc/v1/bench/options');
  await page.goto('/');
  await expect(page).toHaveURL(/\/pqc\/benchmark$/);
  const headers = (await optionsRequest).headers();
  expect(headers['x-benchmark-guest-token']).toMatch(/^[a-f0-9]{64}$/);
  expect(headers.authorization).toBeUndefined();
  await expect(page.getByText('登录 / 注册', { exact: true })).toHaveCount(0);
  await page.getByRole('link', { name: '实验结果', exact: true }).first().click();
  await expect(page).toHaveURL(/\/pqc\/dashboard\/cockpit(?:\?|$)/);
  await expect(page.getByText('登录 / 注册', { exact: true })).toHaveCount(0);
});

test('quick-login as super admin redirects away from /login', async ({ page }) => {
  await page.goto('/login');

  await page.getByRole('button', { name: '超级管理员', exact: true }).click();

  await page.waitForURL(url => !url.pathname.startsWith('/login'), { timeout: 15_000 });
  await expect(page.locator('body')).toContainText('登录成功');
});

test('wrong password keeps user on /login', async ({ page }) => {
  await page.goto('/login');

  const [userInput, pwdInput] = [page.locator('input').nth(0), page.locator('input[type="password"]')];
  await userInput.fill('Soybean');
  await pwdInput.fill('wrongpw99');

  await page.getByRole('button', { name: '确认', exact: true }).click();

  await page.waitForTimeout(2000);
  await expect(page).toHaveURL(/\/login/);
  await expect(page.locator('body')).not.toContainText('登录成功');
});
