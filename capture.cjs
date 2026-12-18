const { createHash } = require('node:crypto');
const path = require('node:path');
const { chromium } = require(process.env.PLAYWRIGHT_MODULE || 'playwright');

const viewports = {
  desktop: { width: 1240, height: 815 },
  mobile: { width: 390, height: 844 },
};

async function observe(browser, origin, id, theme, stage, output, viewport) {
  const context = await browser.newContext({
    viewport: viewports[viewport], isMobile: viewport === 'mobile', hasTouch: viewport === 'mobile',
    reducedMotion: 'reduce', timezoneId: 'UTC', serviceWorkers: 'block',
  });
  try {
    const blocked = [];
    const errors = [];
    await context.route('**/*', route => {
      if (new URL(route.request().url()).origin === origin) return route.continue();
      blocked.push(route.request().url());
      return route.abort();
    });
    const page = await context.newPage();
    page.on('pageerror', error => errors.push(error.message));
    const response = await page.goto(origin + '/?post_type=product&p=' + id, { waitUntil: 'networkidle' });
    if (response.status() !== 200) throw new Error('Expected an HTTP 200 WooCommerce product page');
    await page.getByRole('heading', { name: 'Fjord Table Lamp', exact: true }).waitFor();
    await page.locator('body.theme-' + theme).waitFor();
    await page.evaluate(() => { if (window.jQuery) window.jQuery.fx.off = true; });
    await page.locator('select[name=attribute_finish]').selectOption({ label: 'Moss' });
    await page.locator('select[name=attribute_height]').selectOption({ label: 'Desk' });
    const price = page.locator('.single_variation .woocommerce-variation-price .woocommerce-Price-amount');
    const stock = page.locator('.single_variation .stock');
    await price.waitFor();
    await stock.waitFor();
    const image = page.locator('.woocommerce-product-gallery img').first();
    const source = new URL(await image.evaluate(async item => {
      await item.decode();
      if (!item.naturalWidth) throw new Error('Browser did not decode the actual product photo');
      return item.currentSrc || item.src;
    }));
    if (source.origin !== origin) throw new Error('Product image escaped fixture origin');
    const imageResponse = await context.request.get(source.href, { maxRedirects: 0 });
    if (!imageResponse.ok()) throw new Error('Product photo request failed');
    const variantId = Number(await page.locator('input.variation_id').inputValue());
    const overflow = await page.evaluate(() => document.documentElement.scrollWidth > window.innerWidth + 1);
    if (variantId <= 0 || overflow || blocked.length || errors.length) {
      throw new Error(JSON.stringify({ viewport, variantId, overflow, errors, blockedCount: blocked.length }));
    }
    const filename = [theme, stage, viewport].join('-') + '.png';
    const gallery = await image.boundingBox();
    if (!gallery || gallery.width < 80 || gallery.height < 80) throw new Error('Product image is not visible');
    await page.screenshot({ path: path.join(output, filename), fullPage: viewport === 'mobile', animations: 'disabled' });
    return {
      stage, theme, viewport, filename, gallery, price: (await price.innerText()).trim(), stock: (await stock.innerText()).trim(),
      variant_id: variantId, basename: path.posix.basename(source.pathname),
      image_sha256: createHash('sha256').update(await imageResponse.body()).digest('hex'),
      browser_errors: errors.length, outbound_requests: blocked.length,
    };
  } finally {
    await context.close();
  }
}

async function run() {
  const [origin, id, theme, stage, output] = process.argv.slice(2);
  const url = new URL(origin);
  if (url.origin !== origin || url.protocol !== 'http:' || url.hostname !== '127.0.0.1' || !url.port
      || !/^\d+$/.test(id) || !['stillform', 'atelier'].includes(theme) || !['before', 'broken', 'restored'].includes(stage)) {
    throw new Error('Expected an isolated storefront, owned theme and drill stage');
  }
  const browser = await chromium.launch({
    executablePath: process.env.CHROMIUM_EXECUTABLE || undefined,
    args: ['--disable-gpu', '--disable-background-networking', '--renderer-process-limit=2'],
  });
  try {
    const results = [];
    for (const viewport of Object.keys(viewports)) results.push(await observe(browser, origin, id, theme, stage, output, viewport));
    console.log(JSON.stringify(results));
  } finally {
    await browser.close();
  }
}

run().catch(error => { console.error(error.stack); process.exitCode = 1; });
