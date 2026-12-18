<?php
declare(strict_types=1);

if (PHP_SAPI !== 'cli' || ! is_file('/tmp/juicer-owned-store')) exit(65);
$drill_action = $argv[1] ?? '';
$drill_data = json_decode(stream_get_contents(STDIN) ?: '{}', true, 512, JSON_THROW_ON_ERROR);
if ($drill_action === 'install') {
    define('WP_INSTALLING', true);
    $_SERVER['HTTP_HOST'] = parse_url($drill_data['origin'], PHP_URL_HOST) . ':' . parse_url($drill_data['origin'], PHP_URL_PORT);
    $_SERVER['REQUEST_URI'] = '/';
}
require '/var/www/html/wp-load.php';

const FOCUS_SKU = 'SF-0000-MD';
const CONTROL_SKU = 'CR-0001';
const NEXT_RATE = '8.2500';
const BASE_RATE = '5.0000';

function demand($condition, string $message): void {
    if (!$condition) throw new RuntimeException($message);
}
function opt(string $key, $value): void { update_option($key, $value); }
function cents($value): int { return (int) round((float) $value * 100); }
function money(int $cents): string { return number_format($cents / 100, 2, '.', ''); }

function owned_store(): void {
    demand(get_option('drill_marker') === 'selective-recovery' && WP_HTTP_BLOCK_EXTERNAL, 'wrong_store');
}
function item(string $sku): WC_Product {
    $row = wc_get_product(wc_get_product_id_by_sku($sku));
    demand($row !== false && $row->get_sku() === $sku, 'sku_lookup_failed');
    return $row;
}
function set_values(WC_Product $row, int $price, int $existing): void {
    demand($existing >= 0 && $price > 0, 'invalid_quantity_or_price');
    $row->set_regular_price(money($price));
    $row->set_price(money($price));
    $row->set_manage_stock(true);
    $row->set_stock_quantity($existing);
    $row->set_stock_status($existing > 0 ? 'instock' : 'outofstock');
    demand($row->save() > 0, 'woocommerce_save_failed');
}
function attach_jpeg(WC_Product $row, string $name, string $description): int {
    $blob = wp_upload_bits($name . '.jpg', null, file_get_contents('/tmp/' . $name . '.jpg'));
    demand(empty($blob['error']), 'fixture_upload_failed');
    $post = wp_insert_attachment([
        'post_mime_type'=>'image/jpeg', 'post_title'=>$description, 'post_status'=>'inherit', 'guid'=>$blob['url'],
    ], $blob['file'], $row->get_id(), true);
    demand(!is_wp_error($post) && $post > 0, 'native_attachment_failed');
    update_post_meta($post, '_wp_attachment_image_alt', $description);
    $row->set_image_id($post);
    $row->save();
    return $post;
}
function rate(): string {
    global $wpdb;
    return (string) $wpdb->get_var($wpdb->prepare(
        "SELECT tax_rate FROM {$wpdb->prefix}woocommerce_tax_rates WHERE tax_rate_id=%d",
        (int) get_option('drill_rate')
    ));
}
function set_rate(string $new): void {
    WC_Tax::_update_tax_rate((int) get_option('drill_rate'), ['tax_rate'=>$new]);
    demand(rate() === $new, 'tax_write_failed');
}
function asset(int $id): string {
    $file = get_attached_file($id);
    $uploads = wp_get_upload_dir()['basedir'];
    demand(is_string($file) && str_starts_with($file, $uploads . '/') && is_file($file) && !is_link($file), 'unexpected_asset_path');
    return $file;
}
function put_asset(string $file, string $input): void {
    $target = $file . '.drill-stage';
    demand(is_file($input) && !is_link($input) && !file_exists($target), 'asset_input_or_stage_invalid');
    demand(copy($input, $target) && rename($target, $file), 'atomic_asset_write_failed');
}
function ledger(string $table): string {
    global $wpdb;
    return $wpdb->prefix . 'drill_' . $table;
}
function tx_start(): void {
    global $wpdb;
    demand($wpdb->query('SET SESSION innodb_lock_wait_timeout=6') !== false, 'lock_timeout_failed');
    demand($wpdb->query('START TRANSACTION') !== false, 'transaction_start_failed');
}
function tx_finish(string $instruction): void {
    global $wpdb;
    demand($wpdb->query($instruction) !== false, 'transaction_finish_failed');
}
function sync_parents(array $ids): void {
    foreach (array_unique($ids) as $id) {
        WC_Product_Variable::sync($id);
        wc_delete_product_transients($id);
    }
}
function require_deferred_hook_removed(): void {
    demand(remove_action('shutdown', [WC_Post_Data::class,'do_deferred_product_sync'], 10), 'missing_known_deferred_sync_hook');
}

function seed(int $parents): array {
    global $wpdb;
    owned_store();
    demand($parents >= 8 && $parents <= 640 && !wc_get_product_id_by_sku(FOCUS_SKU), 'invalid_seed_scale');
    foreach ([
        'woocommerce_default_country'=>'US:OR','woocommerce_currency'=>'USD','woocommerce_calc_taxes'=>'yes',
        'woocommerce_prices_include_tax'=>'no','woocommerce_tax_display_shop'=>'incl','woocommerce_tax_based_on'=>'base',
        'woocommerce_default_customer_address'=>'base','woocommerce_stock_format'=>'','woocommerce_coming_soon'=>'no',
    ] as $key=>$value) opt($key,$value);
    switch_theme('stillform');
    $tax = WC_Tax::_insert_tax_rate([
        'tax_rate_country'=>'US','tax_rate_state'=>'OR','tax_rate'=>BASE_RATE,'tax_rate_name'=>'Fixture tax',
        'tax_rate_priority'=>1,'tax_rate_compound'=>0,'tax_rate_shipping'=>0,'tax_rate_order'=>0,'tax_rate_class'=>'',
    ]);
    demand($tax > 0, 'tax_seed_failed');
    opt('drill_rate',$tax);
    require_deferred_hook_removed();

    $m = ledger('mutations');
    $orders = ledger('orders');
    $control = ledger('state');
    demand($wpdb->query("CREATE TABLE $m (
        sku varchar(40) PRIMARY KEY, object_id bigint NOT NULL, parent_id bigint NOT NULL,
        original_cents integer NOT NULL, original_qty integer NOT NULL, modified_cents integer NOT NULL, modified_qty integer NOT NULL
    ) ENGINE=InnoDB") !== false, 'catalog_journal_failed');
    demand($wpdb->query("CREATE TABLE $orders (reference varchar(40) PRIMARY KEY, order_id bigint UNIQUE NOT NULL,
        signature varchar(64) NOT NULL) ENGINE=InnoDB") !== false, 'order_journal_failed');
    demand($wpdb->query("CREATE TABLE $control (id integer PRIMARY KEY, phase varchar(24) NOT NULL) ENGINE=InnoDB") !== false
        && $wpdb->query("INSERT INTO $control VALUES (1,'baseline')") === 1, 'phase_journal_failed');

    $attributes = [];
    foreach (['Finish'=>['Moss','Slate'],'Height'=>['Desk','Tall']] as $label=>$values) {
        $a = new WC_Product_Attribute();
        $a->set_name($label);
        $a->set_options($values);
        $a->set_position(count($attributes));
        $a->set_visible(true);
        $a->set_variation(true);
        $attributes[] = $a;
    }
    $variants = [['Moss','Desk','MD'],['Moss','Tall','MT'],['Slate','Desk','SD'],['Slate','Tall','ST']];
    $focus = 0;
    for ($i=0; $i<$parents; $i++) {
        $p = new WC_Product_Variable();
        $p->set_name($i === 0 ? 'Fjord Table Lamp' : sprintf('Studio Lamp %04d',$i));
        $p->set_short_description('A glazed ceramic base and soft linen shade for an everyday work surface.');
        $p->set_sku(sprintf('SF-%04d',$i));
        $p->set_attributes($attributes);
        $p->set_status('publish');
        $p->set_tax_status('taxable');
        $parent_id = $p->save();
        demand($parent_id > 0, 'parent_insert_failed');
        if ($i === 0) $focus=attach_jpeg($p,'fjord-lamp','Fjord Table Lamp with moss ceramic base');
        foreach ($variants as $ix=>[$finish,$height,$suffix]) {
            $v = new WC_Product_Variation();
            $v->set_status('publish');
            $v->set_parent_id($parent_id);
            $v->set_sku(sprintf('SF-%04d-%s',$i,$suffix));
            $v->set_attributes(['finish'=>$finish,'height'=>$height]);
            $v->set_tax_status('taxable');
            set_values($v,4200+($i%53)*31+$ix*275,20+(($i*7+$ix*2)%13));
        }
        WC_Product_Variable::sync($parent_id);
        if ($i && $i % 75 === 0) wp_cache_flush();
    }
    $c = new WC_Product_Simple();
    $c->set_name('Terra Ribbed Vessel');
    $c->set_sku(CONTROL_SKU);
    $c->set_status('publish');
    $c->set_tax_status('none');
    set_values($c,1990,30);
    $control_asset = attach_jpeg($c,'terra-vase','Terracotta studio vessel with vertical ribs');
    opt('drill_primary_asset',$focus);
    opt('drill_control_asset',$control_asset);
    $file = asset($focus);
    demand(!file_exists('/tmp/drill-image-backup.jpg') && copy($file,'/tmp/drill-image-backup.jpg'), 'media_backup_failed');
    return ['products'=>$parents+1,'variations'=>$parents*4,'image_backup_sha256'=>hash_file('sha256','/tmp/drill-image-backup.jpg')];
}

function phase(?string $new = null): string {
    global $wpdb;
    $table=ledger('state');
    if ($new !== null) {
        demand($wpdb->update($table,['phase'=>$new],['id'=>1]) !== false,'phase_write_failed');
    }
    return (string) $wpdb->get_var("SELECT phase FROM $table WHERE id=1");
}
function catalog(): array {
    global $wpdb;
    $query = "SELECT p.ID, p.post_parent, MAX(CASE WHEN m.meta_key='_sku' THEN m.meta_value END) sku,
        MAX(CASE WHEN m.meta_key='_regular_price' THEN m.meta_value END) regular,
        MAX(CASE WHEN m.meta_key='_price' THEN m.meta_value END) current_price,
        MAX(CASE WHEN m.meta_key='_stock' THEN m.meta_value END) quantity,
        MAX(CASE WHEN m.meta_key='_stock_status' THEN m.meta_value END) stock_state,
        MAX(l.min_price) lookup_min, MAX(l.max_price) lookup_max, MAX(l.stock_quantity) lookup_qty,
        MAX(l.stock_status) lookup_status
        FROM {$wpdb->posts} p JOIN {$wpdb->postmeta} m ON m.post_id=p.ID
        LEFT JOIN {$wpdb->prefix}wc_product_meta_lookup l ON l.product_id=p.ID
        WHERE p.post_type='product_variation' AND p.post_status='publish' AND m.meta_key IN
          ('_sku','_regular_price','_price','_stock','_stock_status')
        GROUP BY p.ID,p.post_parent ORDER BY sku";
    $result = [];
    foreach ($wpdb->get_results($query, ARRAY_A) as $row) {
        demand(cents($row['lookup_min']) === cents($row['current_price'])
            && cents($row['lookup_max']) === cents($row['current_price'])
            && (int) $row['lookup_qty'] === (int) $row['quantity']
            && $row['lookup_status'] === $row['stock_state'], 'catalog_lookup_mismatch');
        $result[] = [(int)$row['ID'],(int)$row['post_parent'],$row['sku'],cents($row['regular']),
            cents($row['current_price']),(int)$row['quantity'],$row['stock_state']];
    }
    return $result;
}
function order_views(): array {
    global $wpdb;
    $table = ledger('orders');
    $all = wc_get_orders(['limit'=>-1,'return'=>'ids']);
    $out = [];
    $used = [];
    foreach ($wpdb->get_results("SELECT reference,order_id FROM $table ORDER BY reference", ARRAY_A) as $entry) {
        $order = wc_get_order((int)$entry['order_id']);
        demand($order && $order->get_created_via() === 'recovery-fixture' && count($order->get_items()) === 1, 'order_readback_failed');
        $line = array_values($order->get_items())[0];
        $p = $line->get_product();
        demand($p, 'order_item_product_missing');
        $out[$entry['reference']] = [
            'id'=>$order->get_id(),'status'=>$order->get_status(),'line_id'=>$line->get_id(),
            'product_id'=>$p->get_id(),'sku'=>$p->get_sku(),'qty'=>(int)$line->get_quantity(),
            'reduced'=>(int)$line->get_meta('_reduced_stock'),'net'=>cents($line->get_total()),
            'tax'=>cents($line->get_total_tax()),'gross'=>cents($order->get_total()),
        ];
        $used[] = $order->get_id();
    }
    sort($all);
    sort($used);
    demand($all === $used, 'untracked_order_detected');
    return $out;
}
function snapshot(): array {
    global $wpdb;
    owned_store();
    $m=ledger('mutations');
    $primary = (int)get_option('drill_primary_asset');
    $control = (int)get_option('drill_control_asset');
    $file = asset($primary);
    $control_file=asset($control);
    return ['versions'=>['wordpress'=>get_bloginfo('version'),'woocommerce'=>WC_VERSION],
        'phase'=>phase(),'rate'=>rate(),'catalog'=>catalog(),'orders'=>order_views(),
        'focus_id'=>item(FOCUS_SKU)->get_parent_id(),'variant_id'=>item(FOCUS_SKU)->get_id(),
        'control'=>['id'=>item(CONTROL_SKU)->get_id(),'stock'=>(int)item(CONTROL_SKU)->get_stock_quantity()],
        'journal'=>(int)$wpdb->get_var("SELECT COUNT(*) FROM $m"),
        'media'=>['id'=>$primary,'basename'=>basename($file),'sha256'=>hash_file('sha256',$file),
            'control_id'=>$control,'control_sha256'=>hash_file('sha256',$control_file)],
    ];
}

function save_chunk(array $rows, bool $journal): void {
    global $wpdb;
    $m=ledger('mutations');
    $parents=[];
    foreach ($rows as [$id,$parent,$sku,$price,$current_price,$stock,$state]) {
        $v=wc_get_product($id);
        demand($price === $current_price && $v->get_sku() === $sku && $v->get_parent_id() === $parent
            && cents($v->get_price()) === $price && $v->get_stock_quantity() === $stock, 'source_changed_during_bulk_edit');
        set_values($v,$price+925,$stock-3);
        if ($journal) demand($wpdb->insert($m,[
            'sku'=>$sku,'object_id'=>$id,'parent_id'=>$parent,'original_cents'=>$price,'original_qty'=>$stock,
            'modified_cents'=>$price+925,'modified_qty'=>$stock-3,
        ]) === 1, 'bulk_journal_write_failed');
        $parents[]=$parent;
    }
    if ($journal) sync_parents($parents);
}
function prime(int $count): array {
    $original = catalog();
    demand(phase() === 'baseline' && rate() === BASE_RATE && $count >= 4 && $count < count($original),
           'unexpected_bulk_start');
    require_deferred_hook_removed();
    $seen=0;
    foreach (array_chunk(array_slice($original,0,$count),128) as $chunk) {
        tx_start();
        try {save_chunk($chunk,true); tx_finish('COMMIT');}
        catch (Throwable $error){tx_finish('ROLLBACK');throw $error;}
        $seen += count($chunk);
        wp_cache_flush();
    }
    tx_start();
    set_rate(NEXT_RATE);
    phase('broken');
    tx_finish('COMMIT');
    put_asset(asset((int)get_option('drill_primary_asset')), '/tmp/terra-vase.jpg');
    return ['committed_rows'=>$seen];
}

function stage_values(int $id, int $cents, int $quantity): void {
    global $wpdb;
    demand($id > 0 && $cents > 0 && $quantity > 0, 'invalid_staged_value');
    // Leave parent sync and shared WooCommerce cache updates until after the order barrier.
    // These are already-initialized variation rows, each found by its physical primary key.
    $keys = ['_price'=>money($cents), '_regular_price'=>money($cents), '_stock'=>(string)$quantity];
    $meta = $wpdb->get_results($wpdb->prepare(
        "SELECT meta_id,meta_key FROM {$wpdb->postmeta} WHERE post_id=%d AND meta_key IN ('_price','_regular_price','_stock')",
        $id
    ), OBJECT_K);
    demand(count($meta) === count($keys) && count(array_unique(array_column($meta,'meta_key'))) === count($keys),
        'staged_metadata_shape_changed');
    foreach ($meta as $meta_id=>$field) {
        demand($wpdb->update($wpdb->postmeta, ['meta_value'=>$keys[$field->meta_key]], ['meta_id'=>$meta_id]) === 1,
            'staged_metadata_write_failed');
    }
    $lookup = $wpdb->prefix . 'wc_product_meta_lookup';
    demand($wpdb->update($lookup,
        ['min_price'=>money($cents),'max_price'=>money($cents),'stock_quantity'=>$quantity], ['product_id'=>$id]) === 1,
        'staged_lookup_write_failed');
}
function gate(string $name, array $facts): void {
    demand(in_array($name,['fault','restore'],true),'invalid_gate');
    $gate = '/tmp/drill-release-' . $name;
    demand(!file_exists($gate),'preexisting_gate');
    fwrite(STDOUT,'DRILL_GATE=' . json_encode($facts, JSON_THROW_ON_ERROR) . "\n");
    fflush(STDOUT);
    $until=microtime(true)+28;
    do {
        clearstatcache(true,$gate);
        if (is_file($gate)) return;
        usleep(85000);
    } while (microtime(true)<$until);
    throw new RuntimeException('isolated_concurrency_gate_timeout');
}
function interrupted(int $offset): array {
    demand(phase()==='broken','bulk_not_started');
    require_deferred_hook_removed();
    $range=array_slice(catalog(),$offset,24);
    demand(count($range)===24,'insufficient_failure_roster');
    tx_start();
    try {
        foreach ($range as [$id,$parent,$sku,$before,$current_price,$quantity]) {
            demand($before === $current_price,'unexpected_staged_price');
            stage_values($id,$before+925,$quantity-3);
        }
        [$id,$parent,$sku,$before]=$range[0];
        demand(cents(wc_get_product($id)->get_price())===$before+925,'interrupted_write_was_not_staged');
        gate('fault',['staged_sku'=>$sku,'modified_price'=>$before+925,'staged_rows'=>count($range)]);
        throw new RuntimeException('forced_bulk_interruption');
    } catch (RuntimeException $reason) {
        tx_finish('ROLLBACK');
        if ($reason->getMessage()!=='forced_bulk_interruption') throw $reason;
        return ['interrupted'=>true,'rolled_back_rows'=>count($range)];
    }
}
function order_event(array $input): array {
    global $wpdb;
    $reference = $input['reference'];
    $sku = $input['sku'];
    $quantity = $input['quantity'];
    demand(in_array($reference,['incoming-A','incoming-B','incoming-C'],true) &&
        in_array($sku,[FOCUS_SKU,CONTROL_SKU],true) && is_int($quantity) && $quantity > 0 && $quantity<=3,'invalid_fixture_order');
    $ledger = ledger('orders');
    $signature = hash('sha256',json_encode([$reference,$sku,$quantity],JSON_THROW_ON_ERROR));
    $existing = $wpdb->get_row($wpdb->prepare("SELECT order_id,signature FROM $ledger WHERE reference=%s",$reference));
    if ($existing) {
        demand($existing->signature===$signature,'conflicting_fixture_order');
        return ['status'=>'already_received','id'=>(int)$existing->order_id];
    }
    add_filter('pre_wp_mail','__return_false',100);
    tx_start();
    try {
        $order = wc_create_order(['status'=>'pending','created_via'=>'recovery-fixture']);
        demand(!is_wp_error($order),'native_order_create_failed');
        $order->set_currency('USD');
        $address=['country'=>'US','state'=>'OR','postcode'=>'97035'];
        $order->set_address($address,'billing');
        $order->set_address($address,'shipping');
        $order->add_product(item($sku),$quantity);
        $order->calculate_totals(true);
        $order->set_status('processing');
        $order->save();
        wc_maybe_reduce_stock_levels($order->get_id());
        demand($wpdb->insert($ledger,['reference'=>$reference,'order_id'=>$order->get_id(),'signature'=>$signature])===1,
               'native_order_journal_failed');
        tx_finish('COMMIT');
        return ['status'=>'received','id'=>$order->get_id()];
    } catch (Throwable $failure) {tx_finish('ROLLBACK');throw $failure;}
}
function restore_media(): array {
    $file = asset((int)get_option('drill_primary_asset'));
    $baseline = hash_file('sha256','/tmp/drill-image-backup.jpg');
    if (hash_file('sha256',$file)===$baseline) return ['status'=>'already_restored'];
    demand(hash_file('sha256',$file)===hash_file('sha256','/tmp/terra-vase.jpg'),'unrecognized_image_change');
    put_asset($file, '/tmp/drill-image-backup.jpg');
    demand(hash_file('sha256',$file)===$baseline,'asset_restore_failed');
    return ['status'=>'restored'];
}
function restore_catalog(): array {
    global $wpdb;
    $state=phase();
    if ($state==='db_restored') return ['status'=>'already_restored'] + ['media'=>restore_media()];
    demand($state==='broken' && rate()===NEXT_RATE, 'unexpected_rollback_source');
    require_deferred_hook_removed();
    $rows=$wpdb->get_results('SELECT * FROM ' . ledger('mutations') . ' ORDER BY sku', ARRAY_A);
    demand(count($rows)>0,'no_rollback_rows');
    $sales=[];
    foreach (order_views() as $line) {
        demand($line['status']==='processing' && $line['reduced']===$line['qty'],'unverified_order_stock_motion');
        $sales[$line['sku']]=($sales[$line['sku']]??0)+$line['reduced'];
    }
    tx_start();
    try {
        $parents=[];
        foreach ($rows as $entry) {
            $v=wc_get_product((int)$entry['object_id']);
            $sold=$sales[$entry['sku']]??0;
            demand($v && $v->get_sku()===$entry['sku'] && $v->get_parent_id()===(int)$entry['parent_id']
                && cents($v->get_price())===(int)$entry['modified_cents']
                && $v->get_stock_quantity()===(int)$entry['modified_qty']-$sold,'rollback_precondition_changed');
            stage_values($v->get_id(),(int)$entry['original_cents'],(int)$entry['original_qty']-$sold);
            $parents[]=(int)$entry['parent_id'];
        }
        gate('restore',['restored_rows_in_transaction'=>count($rows),'preserved_affected_units'=>$sales[FOCUS_SKU]??0]);
        wp_cache_flush();
        sync_parents($parents);
        set_rate(BASE_RATE);
        phase('db_restored');
        tx_finish('COMMIT');
    } catch (Throwable $failure) {tx_finish('ROLLBACK');throw $failure;}
    return ['status'=>'restored','catalog_rows'=>count($rows),'media'=>restore_media()];
}

ob_start();
try {
    if ($drill_action!=='install') owned_store();
    switch ($drill_action) {
        case 'install':
            require_once ABSPATH . 'wp-admin/includes/upgrade.php';
            demand(!is_blog_installed(),'already_installed');
            wp_install('Stillform', 'fixture_admin', 'fixture@example.test', false, '', $drill_data['password']);
            opt('siteurl',$drill_data['origin']); opt('home',$drill_data['origin']); opt('blog_public','0');
            opt('drill_marker','selective-recovery');
            $result=['status'=>'installed']; break;
        case 'activate':
            require_once ABSPATH . 'wp-admin/includes/plugin.php';
            demand(!is_wp_error(activate_plugin('woocommerce/woocommerce.php')),'woocommerce_activation_failed');
            $result=['status'=>'activated']; break;
        case 'seed': $result=seed($drill_data['parents']); break;
        case 'theme':
            demand(in_array($drill_data['theme'],['stillform','atelier'],true),'invalid_fixture_theme');
            switch_theme($drill_data['theme']);
            $result=['theme'=>get_stylesheet()]; break;
        case 'snapshot': $result=snapshot(); break;
        case 'prime': $result=prime($drill_data['count']); break;
        case 'fault': $result=interrupted($drill_data['offset']); break;
        case 'order': $result=order_event($drill_data); break;
        case 'restore': $result=restore_catalog(); break;
        default: throw new RuntimeException('unknown_drill_action');
    }
    ob_end_clean();
    echo json_encode($result,JSON_THROW_ON_ERROR) . "\n";
} catch (Throwable $error) {
    ob_end_clean();
    echo json_encode(['error'=>$error->getMessage()],JSON_THROW_ON_ERROR) . "\n";
    exit(2);
}
