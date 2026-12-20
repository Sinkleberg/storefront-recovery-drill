# WooCommerce storefront recovery drill

![WooCommerce recovery repaired 1,024 changes and preserved all three orders in a local store.](evidence/cover.png)

This fictional WooCommerce exercise reproduces an interrupted bulk update that leaves incorrect variation prices, tax, stock and a swapped product photo visible on a storefront. Recovery uses a keyed catalog journal and original image bytes, preserving incoming native orders and the stock reduction from a sale of the affected variation. The offline comparison lets you inspect the same product on two themes at desktop and mobile widths.

[![Verified before, broken and restored WooCommerce storefront](evidence/storefront-recovery.png)](evidence/storefront-recovery.png)

## Five-minute review

1. Open [index.html](index.html) locally. Compare the native **Fjord Table Lamp** screenshots across the three stages, then switch the theme and viewport.
2. Open a photo crop to inspect the full storefront screenshot. The broken view served a different photo behind the same filename and attachment ID.
3. Expand **Inspect native order records**. Order B recorded one unit of the affected variation at the incorrect price. Recovery kept that stock reduction and the original recorded total of $55.48.
4. Compare the keyed controls and browser results in [evidence/results.json](evidence/results.json). Run the independent fault controls below to see how comparable totals can mask incorrect rows.

## Reproduce locally

Use Python 3.11+, Node.js and a Windows Docker Desktop installation with the local **desktop-linux** context. Pre-cache both pinned official image digests in [isolated.py](isolated.py) and provide the already-vetted official WooCommerce 10.4.3 archive by path. The runner checks the archive digest, runs containers with no published ports or host mounts, uses an internal network, denies remote WordPress HTTP requests and tears down only resources labeled for this exact run. The HTTP relay binds only to an ephemeral localhost port for browser checks.

For the optional browser step, use an existing Playwright installation and compatible Chromium. Point the process environment variable PLAYWRIGHT_MODULE at the installed Playwright module if it is outside Node's resolution path. Set CHROMIUM_EXECUTABLE if using a preinstalled Chromium binary. Pillow is required only for exporting local comparison images, and NumPy and Pillow are required only for regenerating the illustrated product assets.

From this folder, with $env:WOO_ARCHIVE set to the vetted local zip and $env:DRILL_SCRATCH set to a **fresh path** in a disposable folder:

~~~powershell
python -B -m unittest -v test_oracle
$token = 'wcdrill-lab-' + ([guid]::NewGuid().ToString('N').Substring(0,12))
try {
    python -B drill.py --name $token --parents 544 --plugin $env:WOO_ARCHIVE --scratch $env:DRILL_SCRATCH --browser
    if ($LASTEXITCODE -ne 0) { throw 'Storefront drill failed' }
} finally {
    python -B drill.py --name $token --cleanup
    if ($LASTEXITCODE -ne 0) { throw 'Scoped cleanup failed' }
}
node check_report.cjs
~~~

Start with 24 parents if resources are limited. A run writes measurements and native screenshots to the scratch directory. To render a fresh offline comparison from a completed browser run, use python -B export_evidence.py "$env:DRILL_SCRATCH", which replaces the bundled evidence data and crop copies with the new result. The optional second argument to node check_report.cjs is a PNG path for capturing the current offline comparison.

## Controls and scope

- The PHP scenario makes actual WooCommerce product, tax and order changes. A separate Python oracle computes expected cents, SKU and native ID matches, sale quantities, the unrelated product's stock and media byte identity.
- A staged interruption rolls back only the uncommitted work. The earlier bad chunk is repaired through its journal after orders commit on a separate database connection during both the interruption and the recovery.
- Catalog and image recovery are two separately replayable stages. The drill tests repeat recovery and order replay. Order B stayed in the `processing` state throughout recovery. No payment was collected or settled.
- The issue is simulated. The environment uses local fictional products, studio illustrations, orders and a fixture tax rate. The fixture has no payment processing, live checkout, production traffic, refunds, external monitoring, concurrent mutations of the same SKU during a repair or generic WooCommerce plugin compatibility guarantee. Before restoring a journaled variation, the drill checks its SKU, parent, current price and sale-adjusted stock. A separate regular-price edit can be overwritten. Keep other catalog writers paused during the exercise.
