import { test, expect } from '@playwright/test';
import path from 'node:path';
import { signIn } from './auth';

const headers = { 'X-SF-Request': '1' };
const fixturesDir = path.join(__dirname, 'fixtures');

test('mobile chat pins to visualViewport, auto-compacts chrome, and cleans up on navigation', async ({ page }) => {
  await signIn(page);
  const compact = (page.viewportSize()?.width || 1440) <= 900;
  test.skip(!compact, 'Mobile-only virtual keyboard viewport test');

  const ws = await (await page.request.post('/api/workspaces', { headers, data: { name: 'คีย์บอร์ดมือถือ ' + Date.now() } })).json();
  await page.goto(`/assistant?workspace=${ws.id}`);
  const input = page.getByLabel('ข้อความถึง AI', { exact: true });
  await expect(input).toBeVisible();
  await expect(page.locator('.chat-input-hint')).toBeVisible();

  // Simulate iOS visualViewport shrink + offsetTop shift (keyboard pushing viewport).
  await page.evaluate(() => {
    const vv = window.visualViewport;
    if (!vv) return;
    Object.defineProperty(vv, 'height', { configurable: true, get: () => 440 });
    Object.defineProperty(vv, 'offsetTop', { configurable: true, get: () => 260 });
    vv.dispatchEvent(new Event('resize'));
    vv.dispatchEvent(new Event('scroll'));
  });

  await expect.poll(() => page.evaluate(() => document.documentElement.dataset.chatKeyboard)).toBe('open');
  await expect.poll(() => page.evaluate(() => document.documentElement.style.getPropertyValue('--chat-height'))).toBe('440px');
  await expect.poll(() => page.evaluate(() => document.documentElement.style.getPropertyValue('--chat-top'))).toBe('260px');
  await expect(page.locator('.chat-input-hint')).toBeHidden();
  await expect(page.locator('.composer-meta')).toBeHidden();

  const shellBox = await page.locator('.assistant-shell').boundingBox();
  const composerBox = await page.locator('.composer').boundingBox();
  expect(shellBox).not.toBeNull();
  expect(composerBox).not.toBeNull();
  expect(Math.round(shellBox!.y)).toBe(260);
  expect(Math.round(shellBox!.height)).toBe(440);
  expect(composerBox!.y + composerBox!.height).toBeLessThanOrEqual(701);

  // Restore viewport -> composer chrome returns cleanly.
  await page.evaluate(() => {
    const vv = window.visualViewport;
    if (!vv) return;
    Object.defineProperty(vv, 'height', { configurable: true, get: () => window.innerHeight });
    Object.defineProperty(vv, 'offsetTop', { configurable: true, get: () => 0 });
    vv.dispatchEvent(new Event('resize'));
    vv.dispatchEvent(new Event('scroll'));
  });
  await expect.poll(() => page.evaluate(() => document.documentElement.dataset.chatKeyboard || '')).toBe('');
  await expect(page.locator('.chat-input-hint')).toBeVisible();

  // Navigate back to finance dashboard -> viewport lock classes/attrs must be cleaned up.
  await page.locator('.chat-back').click();
  await expect(page.getByRole('heading', { name: 'การเงินของคุณ', exact: true })).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.classList.contains('chat-viewport-lock'))).toBe(false);
  expect(await page.evaluate(() => document.documentElement.dataset.chatKeyboard || '')).toBe('');
});

test('ChatDraftCard supports batch item removal, inline quick-edit, and atomic confirmation', async ({ page }) => {
  await signIn(page);
  const ws = await (await page.request.post('/api/workspaces', { headers, data: { name: 'แก้ร่างบนการ์ด ' + Date.now() } })).json();
  const base = `/api/workspaces/${ws.id}`;
  const room = await (await page.request.post(base + '/conversations', { headers, data: { title: 'ทดสอบการ์ด' } })).json();
  const accounts: { id: string; name: string; kind: string }[] = await (await page.request.get(base + '/accounts')).json();
  const wallet = accounts.find((a) => a.kind === 'asset')!;
  const cat = accounts.find((a) => a.kind === 'expense')!;

  await page.goto(`/assistant?workspace=${ws.id}&conversation=${room.id}`);
  const input = page.getByLabel('ข้อความถึง AI', { exact: true });
  await expect(input).toBeVisible();

  const batchCommand = [
    `บันทึกรายจ่าย กาแฟ 75 บาท บัญชี ${wallet.name} หมวด ${cat.name} วันที่ 2026-10-20`,
    `บันทึกรายจ่าย ข้าวเที่ยง 120 บาท บัญชี ${wallet.name} หมวด ${cat.name} วันที่ 2026-10-20`,
  ].join('\n');
  await input.fill(batchCommand);
  await page.getByRole('button', { name: 'ส่งข้อความ', exact: true }).click();

  const card = page.getByRole('complementary', { name: 'การ์ดยืนยันร่างรายการ' });
  await expect(card).toBeVisible();
  await expect(card).toContainText(wallet.name);
  await expect(card).toContainText(cat.name);
  const firstRowBox = await card.locator('.draft-card-items li').first().boundingBox();
  expect(firstRowBox && firstRowBox.height > 20 && firstRowBox.height < 100).toBe(true);

  // Remove first batch item directly on the card.
  await card.getByRole('button', { name: 'ลบรายการที่ 1', exact: true }).click();
  await expect(card).not.toContainText('กาแฟ');
  await expect(card).toContainText('ข้าวเที่ยง');

  // Inline quick-edit remaining item without calling AI.
  await card.getByRole('button', { name: 'แก้ไข', exact: true }).click();
  await card.getByLabel('รายละเอียดรายการที่ 1', { exact: true }).fill('ข้าวหมูกรอบ');
  await card.getByLabel('จำนวนเงินรายการที่ 1', { exact: true }).fill('150.50');
  await card.getByRole('button', { name: 'บันทึกการแก้', exact: true }).click();

  await expect(card).toContainText('ข้าวหมูกรอบ');
  await expect(card).toContainText('150.50');

  // Confirm posts edited values to the real ledger.
  await card.getByRole('button', { name: 'ยืนยันบันทึก', exact: true }).click();
  await expect(card).toHaveCount(0);

  const report = await (await page.request.get(base + '/transaction-report')).json();
  expect(report.total).toBe(1);
  expect(report.items[0].description).toBe('ข้าวหมูกรอบ');
  expect(report.items[0].amount).toBe(15050);
});

test('statement import uploads real XLSX (auto-pick sheet) and locked PDF end-to-end without mocks', async ({ page }) => {
  await signIn(page);
  const ws = await (await page.request.post('/api/workspaces', { headers, data: { name: 'นำเข้าจริง XLSX PDF ' + Date.now() } })).json();
  const base = `/api/workspaces/${ws.id}`;
  const wallet = await (await page.request.post(base + '/accounts', { headers, data: { name: 'บัญชีธนาคารจริง', kind: 'asset' } })).json();
  const accounts: { id: string; name: string; kind: string }[] = await (await page.request.get(base + '/accounts')).json();
  const expCat = accounts.find((a) => a.kind === 'expense')!;
  const incCat = accounts.find((a) => a.kind === 'income')!;

  await page.goto('/imports?workspace=' + ws.id);
  await page.getByLabel('บัญชีสำหรับนำเข้า').selectOption(wallet.id);

  // Real XLSX upload (Cover + Transactions sheets) -> backend auto-selects Transactions.
  await page.locator('input[type=file]').setInputFiles(path.join(fixturesDir, 'statement-sample.xlsx'));
  await expect(page.getByLabel('เลือกชีต Excel', { exact: true })).toHaveValue('Transactions');
  await expect(page.locator('.import-sample-wrap')).toContainText('กาแฟอเมซอน');
  await expect(page.getByRole('heading', { name: '2. จับคู่คอลัมน์ · 2 รายการ', exact: true })).toBeVisible();

  await page.getByRole('button', { name: 'ตรวจรายการก่อนบันทึก', exact: true }).click();
  await expect(page.getByRole('heading', { name: '3. ตรวจรายการก่อนบันทึก', exact: true })).toBeVisible();
  await page.getByLabel('หมวดแถว 5', { exact: true }).selectOption(expCat.id);
  await page.getByLabel('หมวดแถว 6', { exact: true }).selectOption(incCat.id);
  await page.getByRole('button', { name: 'ทวนก่อนบันทึก 2 รายการ', exact: true }).click();
  await page.getByRole('button', { name: 'ยืนยันและบันทึกทั้งชุด', exact: true }).click();
  await expect(page.getByRole('heading', { name: 'บันทึกแล้ว 2 รายการ', exact: true })).toBeVisible();

  const report = await (await page.request.get(base + '/transaction-report')).json();
  expect(report.total).toBe(2);
  expect(report.expense).toBe(7550);
  expect(report.income).toBe(3000000);

  // Real password-protected PDF upload -> real 422 needs_password -> unlock with 123456.
  await page.getByRole('button', { name: 'นำเข้าไฟล์ถัดไป', exact: true }).click();
  await page.locator('input[type=file]').setInputFiles(path.join(fixturesDir, 'statement-locked.pdf'));
  await expect(page.locator('.import-password-box.needs-attention')).toBeVisible();
  await page.getByLabel('รหัสผ่าน PDF', { exact: true }).fill('123456');
  await page.getByRole('button', { name: 'เปิดอ่าน PDF', exact: true }).click();
  await expect(page.getByRole('heading', { name: '2. จับคู่คอลัมน์ · 2 รายการ', exact: true })).toBeVisible();
  await expect(page.locator('.import-sample-wrap')).toContainText('Coffee Shop');
});
