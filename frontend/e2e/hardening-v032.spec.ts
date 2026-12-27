import { test, expect } from '@playwright/test';
import { signIn } from './auth';

test('v0.3.2 hardening: CSP header, 404 unknown route, persistent shell, modal error & Android label', async ({ page }) => {
  await signIn(page, true);

  // 1. Main app serves Content-Security-Policy & Permissions-Policy headers,
  // and /offline.html keeps its stricter CSP without 'unsafe-inline'.
  const homeResp = await page.request.get('/');
  expect(homeResp.status()).toBe(200);
  expect(homeResp.headers()['content-security-policy']).toContain("default-src 'self'");
  expect(homeResp.headers()['content-security-policy']).toContain("frame-ancestors 'none'");
  const offlineResp = await page.request.get('/offline.html');
  expect(offlineResp.status()).toBe(200);
  expect(offlineResp.headers()['content-security-policy']).toContain("script-src 'self'");
  expect(offlineResp.headers()['content-security-policy']).not.toContain('unsafe-inline');

  // 2. Unknown section returns 404 and renders custom Thai not-found screen.
  const missingResp = await page.request.get('/nonexistent-section-xyz');
  expect(missingResp.status()).toBe(404);
  await page.goto('/nonexistent-section-xyz');
  await expect(page.getByRole('heading', { name: 'ไม่พบหน้าที่คุณกำลังเปิด' })).toBeVisible();

  // 3. API docs are disabled by default and API emits X-Frame-Options: DENY.
  const docsResp = await page.request.get('/api/docs');
  expect(docsResp.status()).toBe(404);
  const healthResp = await page.request.get('/api/health');
  expect(healthResp.status()).toBe(200);
  expect(healthResp.headers()['x-frame-options']).toBe('DENY');

  // 4. Persistent shell resets scroll-to-top on route change & cross-tab vault epoch blocks resurrection.
  await page.goto('/');
  await page.evaluate(() => window.scrollTo(0, 600));
  await page.goto('/settings');
  await expect.poll(() => page.evaluate(() => window.scrollY)).toBe(0);

  const epochBlocked = await page.evaluate(async () => {
    const url = '/offline-store.js';
    const mod = await import(url);
    await mod.saveVault({ version: 1, user_id: 'u1', workspace_id: 'w1', workspace_name: 'W', saved_at: Date.now(), accounts: [], transactions: [], drafts: [] }, 'Strong-Pass-1234');
    const opened = await mod.unlockVaultWithKey('Strong-Pass-1234');
    mod.clearVault();
    try {
      await mod.saveVaultWithKey(opened.data, opened.cryptoKey, opened.salt, opened.iterations, opened.epoch);
      return false;
    } catch {
      return !mod.hasVault();
    }
  });
  expect(epochBlocked).toBe(true);

  // 4. TransactionDialog renders API errors visibly INSIDE the top-layer modal.
  await page.goto('/transactions');
  await page.getByRole('button', { name: 'เพิ่มรายการ' }).click();
  const dialog = page.locator('dialog.entry-dialog[open]');
  await expect(dialog).toBeVisible();
  await page.route('**/api/workspaces/*/transactions', (route) =>
    route.fulfill({ status: 422, contentType: 'application/json', body: JSON.stringify({ detail: 'ข้อผิดพลาดทดสอบในโมดัล' }) }),
  );
  await dialog.locator('input[name="amount"]').fill('1,250.50');
  await dialog.locator('input[name="description"]').fill('ทดสอบแสดง error ในโมดัล');
  await dialog.locator('select[name="account_id"]').selectOption({ index: 1 });
  await dialog.locator('select[name="category_id"]').selectOption({ index: 1 });
  await dialog.getByRole('button', { name: 'บันทึกรายการ' }).click();
  await expect(dialog.getByRole('alert')).toContainText('ข้อผิดพลาดทดสอบในโมดัล');
  await page.unroute('**/api/workspaces/*/transactions');
  await dialog.getByRole('button', { name: 'ยกเลิก' }).click();

  // 5. Account Security displays Android User-Agent as Android (not Linux) and shows Telegram section.
  await page.route('**/api/auth/sessions*', (route) =>
    route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({
        items: [
          {
            id: 'android-test-session',
            current: true,
            expires: Math.floor(Date.now() / 1000) + 86400,
            created_at: Math.floor(Date.now() / 1000) - 60,
            user_agent: 'Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 Chrome/126.0.0.0 Mobile Safari/537.36',
          },
        ],
        has_more: false,
      }),
    }),
  );
  await page.goto('/settings');
  await expect(page.getByText('Chrome · Android · อุปกรณ์นี้')).toBeVisible();
  await expect(page.getByRole('heading', { name: 'การเชื่อมต่อ Telegram' })).toBeVisible();
  await page.unroute('**/api/auth/sessions*');
});
