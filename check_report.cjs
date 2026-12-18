const assert = require('node:assert/strict');
const path = require('node:path');
const { pathToFileURL } = require('node:url');
const { chromium } = require(process.env.PLAYWRIGHT_MODULE || 'playwright');

const source = pathToFileURL(path.join(__dirname, 'index.html')).href;

async function testReport() {
  const browser = await chromium.launch({
    executablePath: process.env.CHROMIUM_EXECUTABLE || undefined,
    args: ['--disable-gpu', '--disable-background-networking', '--renderer-process-limit=2'],
  });
  try {
    for (const viewport of [{ width: 1344, height: 850 }, { width: 390, height: 844 }]) {
      const context = await browser.newContext({
        viewport, deviceScaleFactor: 2, serviceWorkers: 'block', reducedMotion: 'reduce',
      });
      const remote = [];
      const errors = [];
      await context.route('**/*', route => {
        const url = route.request().url();
        if (url.startsWith('file:')) return route.continue();
        remote.push(url);
        return route.abort();
      });
      const page = await context.newPage();
      page.on('pageerror', error => errors.push(error.message));
      await page.goto(source);
      await page.getByRole('heading', { name: 'Storefront recovery', exact: true }).waitFor();
      assert.equal(await page.locator('#orders').textContent(), '3');
      assert.equal(await page.locator('#gross').textContent(), '$154.98');
      assert.equal(await page.locator('.stage .price').allTextContents().then(items => items.join('|')), '$44.10|$55.48|$44.10');
      assert.deepEqual(await page.locator('.stage .stock').allTextContents(), ['20 in stock', '16 in stock', '19 in stock']);
      assert.deepEqual(await page.locator('.stage .rate').allTextContents(), ['5% tax', '8.25% tax', '5% tax']);
      if (viewport.width === 1344 && process.argv[2]) {
        const area = await page.locator('.journal').boundingBox();
        const clip = {x: 0, y: 0, width: viewport.width, height: Math.max(760, Math.ceil(area.y + area.height + 11))};
        await page.screenshot({ path: process.argv[2], clip, animations: 'disabled' });
      }
      await page.getByText('Atelier', { exact: true }).click();
      await page.getByText('Mobile', { exact: true }).click();
      for (const [index, stage] of ['before', 'broken', 'restored'].entries()) {
        const photo = page.locator('.photo img').nth(index);
        assert.equal(await photo.getAttribute('src'), 'evidence/crops/atelier-' + stage + '-mobile.jpg');
        assert.equal(await photo.evaluate(async image => {
          await image.decode();
          return Boolean(image.naturalWidth);
        }), true);
      }
      assert.equal(await page.evaluate(() => document.documentElement.scrollWidth > window.innerWidth + 1), false);
      await page.getByText('Inspect native order records').click();
      const rows = await page.locator('#sales tr').allTextContents();
      assert.equal(rows.length, 3);
      assert.match(rows[1], /incoming-B.*SF-0000-MD.*processing.*\$55.48/);
      assert.deepEqual(remote, []);
      assert.deepEqual(errors, []);
      await context.close();
    }
    console.log('Offline report verified at 1344 and 390 widths: measured prices and stock, photo and theme controls, order audit and zero external requests.');
  } finally {
    await browser.close();
  }
}

testReport().catch(error => {
  console.error(error.stack);
  process.exitCode = 1;
});
