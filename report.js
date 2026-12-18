'use strict';

const run = window.STOREFRONT_DRILL;
const number = new Intl.NumberFormat('en-US');
const currency = new Intl.NumberFormat('en-US', { style: 'currency', currency: 'USD' });
const orders = Object.entries(run.orders);
const text = (id, value) => { document.getElementById(id).textContent = value; };

text('variations', number.format(run.catalog_variations));
text('orders', orders.length);
text('changed', number.format(run.committed_bad_rows));
text('interrupted', number.format(run.interrupted_uncommitted_rows));
text('gross', currency.format(orders.reduce((sum, [, sale]) => sum + sale.gross, 0) / 100));

for (const [ref, sale] of orders) {
  const row = document.createElement('tr');
  for (const value of [ref, sale.id, sale.sku, sale.qty, sale.status, currency.format(sale.gross / 100)]) {
    const cell = document.createElement('td');
    cell.textContent = value;
    row.append(cell);
  }
  document.getElementById('sales').append(row);
}

const rateByStage = { before: run.initial.rate, broken: run.broken.rate, restored: run.recovered.rate };

function show() {
  const theme = document.querySelector('input[name="theme"]:checked').value;
  const viewport = document.querySelector('input[name="viewport"]:checked').value;
  document.body.dataset.viewport = viewport;
  for (const article of document.querySelectorAll('.stage')) {
    const frame = run.browser.find(item => item.theme === theme && item.viewport === viewport
      && item.stage === article.dataset.stage);
    const link = article.querySelector('.photo');
    link.href = 'evidence/storefront/' + frame.filename;
    link.querySelector('img').src = 'evidence/crops/' + frame.filename.replace('.png', '.jpg');
    link.setAttribute('aria-label', 'Open ' + theme + ' ' + viewport + ' storefront screenshot ' + frame.stage);
    article.querySelector('.price').textContent = frame.price;
    article.querySelector('.stock').textContent = frame.stock;
    article.querySelector('.rate').textContent = Number(rateByStage[frame.stage]) + '% tax';
  }
}

for (const selector of document.querySelectorAll('.selectors input')) selector.addEventListener('change', show);
show();
