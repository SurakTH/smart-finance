import {signIn} from './auth';
import {test,expect} from '@playwright/test';
import packageInfo from '../package.json';
import {createHmac} from 'node:crypto';

test('settings identifies the installed application build', async ({page}) => {
 await signIn(page);
 await page.goto('/settings');
 const revision = process.env.SF_BUILD_SHA;
 const label = `Smart Finance v${packageInfo.version}${revision ? ` · ${revision.slice(0, 7)}` : ''}`;
 await expect(page.locator('#account-settings').getByText(label, {exact: true})).toBeVisible();
 const openapi = await page.request.get('/api/openapi.json');
 if (openapi.ok()) {
  const schema = await openapi.json();
  expect(schema.info.version).toBe(packageInfo.version);
 } else {
  expect(openapi.status()).toBe(404);
 }
});

test('personal name, password validation, session revocation and new login',async({page,browser},info)=>{
 await signIn(page);const headers={'X-SF-Request':'1'};
 const created=await page.request.post('/api/workspaces',{headers,data:{name:'ตั้งค่าบัญชีทดสอบ '+info.project.name+' '+Date.now()}});expect(created.ok()).toBe(true);const wid=(await created.json()).id;
 const email=`profile-${crypto.randomUUID()}@example.test`,password=crypto.randomUUID()+'Ab1!',newPassword=crypto.randomUUID()+'Cd2!';
 const invitation=await page.request.post(`/api/workspaces/${wid}/invitations`,{headers,data:{email}});expect(invitation.ok()).toBe(true);const {token}=await invitation.json();
 const context=await browser.newContext({baseURL:process.env.SF_BASE_URL||'http://localhost:8080',viewport:page.viewportSize()!});const other=await browser.newContext({baseURL:process.env.SF_BASE_URL||'http://localhost:8080'});
 try{
  expect((await context.request.post('/api/auth/register-invite',{headers,data:{email,password,token}})).ok()).toBe(true);
  expect((await other.request.post('/api/auth/login',{headers,data:{email,password}})).ok()).toBe(true);
  const account=await context.newPage();await account.goto('/settings');await account.getByLabel('ชื่อที่แสดง',{exact:true}).fill('สมุดเงินของฉัน');await account.getByRole('button',{name:'บันทึกชื่อ',exact:true}).click();await expect(account.locator('.account-settings [role=status]')).toContainText('บันทึกชื่อ');await account.reload();await expect(account.getByLabel('ชื่อที่แสดง',{exact:true})).toHaveValue('สมุดเงินของฉัน');await expect(account.getByLabel('อีเมลเข้าสู่ระบบ',{exact:true})).toHaveValue(email);await expect(account.getByLabel('อีเมลเข้าสู่ระบบ',{exact:true})).toHaveAttribute('readonly','');
  async function fill(current:string,confirm:string){await account.getByLabel('รหัสผ่านปัจจุบัน',{exact:true}).fill(current);await account.getByLabel('รหัสผ่านใหม่',{exact:true}).fill(newPassword);await account.getByLabel('ยืนยันรหัสผ่านใหม่',{exact:true}).fill(confirm);await account.getByRole('button',{name:'เปลี่ยนรหัสผ่าน',exact:true}).click();}
  await fill(password,'different-confirmation');await expect(account.locator('.account-settings [role=alert]')).toContainText('ไม่ตรงกัน');await fill('wrong-password',newPassword);await expect(account.locator('.account-settings [role=alert]')).toContainText('ปัจจุบันไม่ถูกต้อง');expect((await other.request.get('/api/auth/me')).ok()).toBe(true);
  await fill(password,newPassword);await expect(account.locator('.account-settings [role=status]')).toContainText('เปลี่ยนรหัสผ่านแล้ว');await expect(account.getByLabel('รหัสผ่านปัจจุบัน',{exact:true})).toHaveValue('');expect((await other.request.get('/api/auth/me')).status()).toBe(401);expect((await context.request.get('/api/auth/me')).ok()).toBe(true);await account.reload();await expect(account.getByLabel('ชื่อที่แสดง',{exact:true})).toHaveValue('สมุดเงินของฉัน');await account.locator('#account-settings').screenshot({path:`../artifacts/account-settings-${info.project.name}.png`});expect(await account.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1)).toBe(true);
  expect((await other.request.post('/api/auth/login',{headers,data:{email,password}})).status()).toBe(401);
  const loginPage=await other.newPage();await loginPage.goto('/');await loginPage.getByLabel('อีเมล',{exact:true}).fill(email);await loginPage.getByLabel('รหัสผ่าน',{exact:true}).fill(newPassword);await loginPage.getByRole('button',{name:'เข้าสู่ระบบ',exact:true}).click();await expect(loginPage.getByRole('heading',{name:'การเงินของคุณ',exact:true})).toBeVisible();expect((await(await other.request.get('/api/auth/me')).json()).name).toBe('สมุดเงินของฉัน');
 }finally{await context.close();await other.close();}
});

function authenticatorCode(secret: string) {
 const base32 = 'ABCDEFGHIJKLMNOPQRSTUVWXYZ234567';
 const bits = [...secret].map(char => base32.indexOf(char).toString(2).padStart(5, '0')).join('');
 const key = Buffer.from(bits.match(/.{8}/g)!.map(chunk => parseInt(chunk, 2)));
 const counter = Buffer.alloc(8);
 counter.writeBigUInt64BE(BigInt(Math.floor(Date.now() / 30000)));
 const digest = createHmac('sha1', key).update(counter).digest();
 return ((digest.readUInt32BE(digest.at(-1)! & 15) & 0x7fffffff) % 1_000_000).toString().padStart(6, '0');
}

test('a user enrolls an authenticator and revokes another device after recovery login', async ({page, browser}) => {
 await signIn(page);
 const headers = {'X-SF-Request': '1'};
 const workspace = await (await page.request.post('/api/workspaces', {headers, data:{name:'Authenticator '+crypto.randomUUID()}})).json();
 const email = `authenticator-${crypto.randomUUID()}@example.test`;
 const password = crypto.randomUUID() + 'ab!';
 const invitation = await page.request.post(`/api/workspaces/${workspace.id}/invitations`, {headers, data:{email}});
 expect(invitation.ok()).toBe(true);
 const {token} = await invitation.json();
 const options = {baseURL: process.env.SF_BASE_URL || 'http://localhost:8080', viewport: page.viewportSize()!};
 const enrolled = await browser.newContext(options);
 const second = await browser.newContext(options);
 try {
  const registered = await enrolled.request.post('/api/auth/register-invite', {headers, data:{email,password,token}});
  expect(registered.ok()).toBe(true);
  const settings = await enrolled.newPage();
  await settings.goto('/settings');
  const security = settings.getByRole('region',{name:'ความปลอดภัยของบัญชี'});
  await security.getByRole('button',{name:'เปิดการยืนยันสองขั้นตอน',exact:true}).click();
  await security.getByLabel('รหัสผ่านปัจจุบันสำหรับความปลอดภัย').fill(password);
  await security.getByRole('button',{name:'สร้างคีย์ตั้งค่า'}).click();
  const secret = security.locator('code[aria-label="คีย์ตั้งค่าแอปยืนยันตัวตน"]');
  await expect(secret).not.toBeEmpty();
  await security.getByLabel('รหัส 6 หลักจากแอปยืนยันตัวตน').fill(authenticatorCode((await secret.textContent())!));
  await security.getByRole('button',{name:'ยืนยันเปิดสองขั้นตอน'}).click();
  const recovery = security.getByRole('list',{name:'รหัสสำรอง'}).getByRole('listitem');
  await expect(recovery).toHaveCount(10);
  const code = (await recovery.first().textContent())!;
  await security.getByRole('button',{name:'เก็บรหัสแล้ว'}).click();
  const login = await second.newPage();
  await login.goto('/');
  await login.getByLabel('อีเมล',{exact:true}).fill(email);
  await login.getByLabel('รหัสผ่าน',{exact:true}).fill(password);
  await login.getByRole('button',{name:'เข้าสู่ระบบ',exact:true}).click();
  await login.getByLabel('รหัสยืนยันสองขั้นตอนหรือรหัสสำรอง').fill(code);
  await login.getByRole('button',{name:'เข้าสู่ระบบ',exact:true}).click();
  await expect(login.getByRole('heading',{name:'การเงินของคุณ',exact:true})).toBeVisible();
  await settings.reload();
  await expect(security).toContainText('รหัสสำรองเหลือ 9 รหัส');
  await security.getByRole('button',{name:'ออกจากระบบอุปกรณ์นี้'}).click();
  await expect(security.getByRole('status')).toContainText('ออกจากระบบอุปกรณ์ที่เลือกแล้ว');
  expect((await second.request.get('/api/auth/me')).status()).toBe(401);
  expect((await enrolled.request.get('/api/auth/me')).ok()).toBe(true);
 } finally {
  await enrolled.close();
  await second.close();
 }
});
