import {expect, test} from '@playwright/test';
import {createServer} from 'node:http';
import {once} from 'node:events';
import {readFile} from 'node:fs/promises';
import {extname, join} from 'node:path';

test('an unreachable server opens the offline vault while the browser is online', async ({page}) => {
 const contentTypes: Record<string, string> = {
  '.html': 'text/html; charset=utf-8', '.js': 'text/javascript', '.css': 'text/css',
  '.png': 'image/png', '.svg': 'image/svg+xml', '.webmanifest': 'application/manifest+json',
 };
 const files = new Map<string, Buffer>(await Promise.all([
  'sw.js', 'offline.html', 'offline.js', 'offline.css', 'offline-store.js',
  'manifest.webmanifest', 'icon.svg', 'icon-192.png', 'icon-512.png',
 ].map(async name => [`/${name}`, await readFile(join(process.cwd(), 'public', name))] as const)));
 let mode: 'online' | 'stalled' | 'gateway' = 'online';
 let stalledLaunches = 0;
 const server = createServer((req, res) => {
  const path = new URL(req.url!, 'http://localhost').pathname;
  if (mode === 'stalled') {
   // Keep sockets open without sending headers, as with a private IP outside its LAN.
   if (path === '/') stalledLaunches++;
   return;
  }
  if (mode === 'gateway') {
   res.writeHead(504).end('Gateway Timeout');
   return;
  }
  if (path === '/api/health') {
   res.writeHead(200, {'Content-Type': 'application/json'}).end('{"status":"ok"}');
   return;
  }
  const file = files.get(path);
  if (file) {
   res.writeHead(200, {'Content-Type': contentTypes[extname(path)], 'Cache-Control': 'no-store'}).end(file);
   return;
  }
  res.writeHead(200, {'Content-Type': contentTypes['.html']}).end('<h1>Smart Finance online</h1>');
 });
 server.listen(0, '127.0.0.1');
 await once(server, 'listening');
 const address = server.address();
 if (!address || typeof address === 'string') throw new Error('Missing test server address');
 const origin = `http://127.0.0.1:${address.port}`;
 const passphrase = 'offline-test-passphrase';
 try {
  await page.goto(origin);
  await page.evaluate(async passphrase => {
   await navigator.serviceWorker.register('/sw.js');
   await navigator.serviceWorker.ready;
   if (!navigator.serviceWorker.controller) {
    await new Promise<void>(resolve => navigator.serviceWorker.addEventListener('controllerchange', () => resolve(), {once: true}));
   }
   const modulePath = '/offline-store.js';
   const {saveVault} = await import(modulePath);
   await saveVault({version:1,user_id:'test-user',workspace_id:'test-space',workspace_name:'การเงินทดสอบ',
    saved_at:Date.now(),accounts:[{name:'เงินสดทดสอบ',kind:'asset',balance:2000}],transactions:[],drafts:[]},passphrase);
  }, passphrase);

  mode = 'stalled';
  await page.goto(origin, {waitUntil:'domcontentloaded', timeout:5500});
  expect(stalledLaunches).toBeGreaterThan(0);
  expect(await page.evaluate(() => navigator.onLine)).toBe(true);
  await expect(page.getByRole('heading', {name:'พร้อมแม้ออฟไลน์'})).toBeVisible();
  await page.getByLabel('รหัสปลดล็อกออฟไลน์').fill(passphrase);
  await page.getByRole('button', {name:'ปลดล็อก', exact:true}).click();
  await expect(page.getByText('เงินสดทดสอบ')).toBeVisible();
  await page.getByLabel('ข้อความร่างรายการ').fill('ค่ากาแฟนอกวงแลน');
  await page.getByRole('button', {name:'เก็บร่างบนเครื่อง'}).click();
  await expect(page.getByRole('button', {name:'ส่งร่างให้ทวน'})).toBeDisabled();

  mode = 'online';
  await page.getByRole('button', {name:'ตรวจการเชื่อมต่อ'}).click();
  await expect(page.getByRole('button', {name:'ส่งร่างให้ทวน'})).toBeEnabled();
  await page.getByRole('link', {name:'← Smart Finance'}).click();
  await expect(page.getByRole('heading', {name:'Smart Finance online'})).toBeVisible();

  mode = 'gateway';
  await page.goto(`${origin}/transactions`, {waitUntil:'domcontentloaded', timeout:5500});
  await expect(page.getByRole('heading', {name:'พร้อมแม้ออฟไลน์'})).toBeVisible();
  await page.getByLabel('รหัสปลดล็อกออฟไลน์').fill(passphrase);
  await page.getByRole('button', {name:'ปลดล็อก', exact:true}).click();
  await expect(page.locator('.draft')).toContainText('ค่ากาแฟนอกวงแลน');
 } finally {
  const closed = once(server, 'close');
  server.close();
  server.closeAllConnections();
  await closed;
 }
});
