import {mkdir, readFile} from 'node:fs/promises';
import {resolve} from 'node:path';
import {chromium} from '@playwright/test';

const target = process.argv[2];
if (!target) throw new Error('Pass an output directory for the synthetic receipt PNGs');
const manifest = new URL('../../scripts/fixtures/thai-beta-receipts.json', import.meta.url);
const cases = JSON.parse(await readFile(manifest, 'utf8'));
const font = new URL('../node_modules/@fontsource/ibm-plex-sans-thai/files/', import.meta.url);
const fonts = await Promise.all(['thai', 'latin'].map(async subset => {
 const file = new URL(`ibm-plex-sans-thai-${subset}-400-normal.woff2`, font);
 return (await readFile(file)).toString('base64');
}));

await mkdir(target, {recursive: true});
const browser = await chromium.launch(process.env.SF_CHROME_PATH ? {executablePath: process.env.SF_CHROME_PATH} : {});
try {
 const page = await browser.newPage({viewport: {width: 760, height: 540}});
 await page.setContent(`<style>
  @font-face{font-family:Plex;src:url(data:font/woff2;base64,${fonts[0]});unicode-range:U+0E00-0E7F}
  @font-face{font-family:Plex;src:url(data:font/woff2;base64,${fonts[1]});unicode-range:U+0000-00FF}
  body{font:28px Plex,sans-serif;margin:48px;color:#192620;background:#fff}
  header{font-size:21px;color:#40574c;border-bottom:2px solid #c2d1c8;padding-bottom:14px}
  p{margin:14px 0}
 </style><header>เอกสารสังเคราะห์สำหรับทดสอบ · ไม่มีการจ่ายเงินจริง</header><main></main>`);
 for (const fixture of cases) {
  await page.evaluate(async lines => {
   document.querySelector('main').replaceChildren(...lines.map(line => {
    const row = document.createElement('p');
    row.textContent = line;
    return row;
   }));
   await document.fonts.ready;
  }, fixture.lines);
  await page.screenshot({path: resolve(target, `${fixture.id}.png`)});
 }
} finally {
 await browser.close();
}
