"""Run guarded selective catalog and media recovery while native orders commit."""
import argparse
from contextlib import contextmanager
from hashlib import file_digest
import json
from pathlib import Path
from queue import Queue, Empty
import subprocess
import threading
import time

from isolated import Store, CONTEXT, PLUGIN_SHA256, invoke
from oracle import compare, insist, storefront_expected, verify_orders

ROOT=Path(__file__).resolve().parent
THEMES=("stillform","atelier")


@contextmanager
def parked_operation(store, challenge, log, action, data):
    # A separate php process prints a durable-stage marker, then waits inside its transaction.
    reason = f"/tmp/drill-release-{challenge}"
    command=["docker","--context",CONTEXT,"exec","-i",store.wp,"php","/tmp/store.php",action]
    with log.open("x",encoding="utf8") as output:
        proc=subprocess.Popen(command,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,
                              text=True,encoding="utf8",bufsize=1)
        feed=Queue()
        def read():
            for line in proc.stdout:
                output.write(line)
                output.flush()
                feed.put(line.rstrip())
            feed.put(None)
        reader=threading.Thread(target=read,daemon=True)
        reader.start()
        try:
            with proc.stdin:
                proc.stdin.write(json.dumps(data))
            deadline=time.monotonic()+145
            evidence=None
            while time.monotonic()<deadline:
                try: row=feed.get(timeout=.25)
                except Empty: continue
                if row is None: break
                if row.startswith("DRILL_GATE="):
                    evidence=json.loads(row.split("=",1)[1])
                    break
            insist(evidence is not None and proc.poll() is None,f"Expected open {challenge} transaction did not reach its gate")
            yield evidence, proc, feed
        finally:
            if proc.poll() is None:
                store.docker("exec",store.wp,"touch",reason)
                try: proc.wait(timeout=60)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=5)
            reader.join(timeout=3)
            proc.stdout.close()
        insist(proc.returncode==0,f"{challenge} worker failed")


def reply(feed):
    responses=[]
    while not feed.empty():
        line=feed.get()
        if line and line.startswith("{"):
            responses.append(json.loads(line))
    insist(len(responses)==1,"Expected one native operation response")
    return responses[0]


def photo_snapshot(store,site,stage,scratch):
    result=[]
    for theme in THEMES:
        insist(store.php("theme",{"theme":theme})=={"theme":theme},"Native theme failed to switch")
        work=invoke(["node",str(ROOT/"capture.cjs"),store.origin,str(site["focus_id"]),theme,stage,str(scratch)],timeout=95)
        data=json.loads(work.stdout)
        for view in data:
            insist({k:view[k] for k in ("price","stock")}==storefront_expected(stage),
                   f"{stage} {theme}: native price or availability differs: {view}")
            insist(view["image_sha256"]==site["media"]["sha256"] and view["basename"]==site["media"]["basename"]
                   and view["variant_id"]==site["variant_id"],"Browser viewed the wrong asset, file name or variation")
            insist(view["browser_errors"]==view["outbound_requests"]==0,"Storefront console or network error")
        result.extend(data)
    return result


def create_order(store,ref,sku,qty):
    response=store.php("order",{"reference":ref,"sku":sku,"quantity":qty},timeout=24)
    insist(response["status"]=="received","Expected new fictional order")
    return response["id"]


def scenario(store, plugin, scratch, parents, with_browser):
    seed=store.start(plugin,parents)
    n=parents*4
    prime=min(1024,n//2)
    insist(seed["variations"]==n,"Catalog generation missed records")
    before=store.php("snapshot")
    insist(seed["image_backup_sha256"]==before["media"]["sha256"],"Original image backup does not match")
    initial=compare(before,before,parents,prime,"baseline")
    verify_orders(before,0)
    pictures=photo_snapshot(store,before,"before",scratch) if with_browser else []
    insist(store.php("prime",{"count":prime},timeout=150)=={"committed_rows":prime},"Bulk checkpoint not committed")

    with parked_operation(store,"fault",scratch/"bulk-interruption.log","fault",{"offset":prime}) as barrier:
        proof,proc,feed=barrier
        first_order=create_order(store,"incoming-A","CR-0001",2)
        outside=store.php("snapshot")
        verify_orders(outside,1)
        staged_actual={row[2]:row[4] for row in outside["catalog"]}
        insist(proc.poll() is None and staged_actual[proof["staged_sku"]]==proof["modified_price"]-925,
               "Other connection did not observe the uncommitted boundary")
        insist(proof["staged_rows"]==24 and outside["journal"]==prime,"Earlier successful chunk or staged count differs")
    native_failure=reply(feed)
    insist(native_failure=={"interrupted":True,"rolled_back_rows":24},"The interrupted transaction was not rolled back")
    affected_order=create_order(store,"incoming-B","SF-0000-MD",1)
    broken=store.php("snapshot")
    sales_before=verify_orders(broken,2)
    broken_result=compare(broken,before,parents,prime,"broken")
    pictures.extend(photo_snapshot(store,broken,"broken",scratch) if with_browser else [])

    with parked_operation(store,"restore",scratch/"catalog-restore.log","restore",{}) as barrier:
        recovering,proc,feed=barrier
        last_order=create_order(store,"incoming-C","CR-0001",3)
        visible=store.php("snapshot")
        preserved=verify_orders(visible,3)
        insist(proc.poll() is None and visible["rate"]==broken["rate"] and visible["media"]==broken["media"],
               "Uncommitted recovery was unexpectedly visible to other transactions")
        insist({k:preserved[k] for k in sales_before}==sales_before,"An earlier order changed before recovery completed")
        insist(recovering=={"restored_rows_in_transaction":prime,"preserved_affected_units":1},"Recovery staged the wrong catalog rows")
    native_restore=reply(feed)
    insist(native_restore=={"status":"restored","catalog_rows":prime,"media":{"status":"restored"}},"Scoped recovery failed")
    after=store.php("snapshot")
    final_sales=verify_orders(after,3)
    insist(final_sales==preserved and [order["id"] for order in final_sales.values()]==[first_order,affected_order,last_order],
           "An order ID, line, amount, status or stock effect changed across recovery")
    restored=compare(after,before,parents,prime,"restored")
    pictures.extend(photo_snapshot(store,after,"restored",scratch) if with_browser else [])
    repeated=store.php("restore")
    replayed=store.php("order",{"reference":"incoming-B","sku":"SF-0000-MD","quantity":1})
    conflict=store.php("order",{"reference":"incoming-B","sku":"SF-0000-MD","quantity":2},expected=2)
    insist(conflict=={"error":"conflicting_fixture_order"},"Conflicting replay did not fail closed")
    no_op=store.php("snapshot")
    insist(repeated=={"status":"already_restored","media":{"status":"already_restored"}} and no_op==after,
           "Re-running catalog/image recovery changed any row")
    insist(replayed=={"status":"already_received","id":affected_order},"Order replay changed the order identity")
    return {"versions":before["versions"],"fictional":True,"catalog_products":seed["products"],"catalog_parents":parents,
        "catalog_variations":n,"committed_bad_rows":prime,"interrupted_uncommitted_rows":24,
        "initial":initial,"broken":broken_result,"recovered":restored,"orders":final_sales,
        "browser":pictures,"asset_backup_verified":True,"affected_variation_id":after["variant_id"],
        "checks":{"all_variations_keyed":True,"two_held_transaction_orders":True,"latest_order_values_preserved":True,
                  "affected_product_sale_stock_preserved":True,"repeat_updates_zero":True,
                  "order_replay_same_id":True,"conflicting_order_rejected":True,"native_lookup_matches":True}}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--name",required=True)
    parser.add_argument("--parents",type=int)
    parser.add_argument("--scratch",type=Path)
    parser.add_argument("--plugin",type=Path)
    parser.add_argument("--cleanup",action="store_true")
    parser.add_argument("--browser",action="store_true")
    args=parser.parse_args()
    store=Store(args.name)
    if args.cleanup:
        store.cleanup()
        return
    insist(args.plugin and args.scratch and 16<=args.parents<=640,"A valid guarded fixture scale and cache are required")
    with args.plugin.open("rb") as archive:
        insist(file_digest(archive,"sha256").hexdigest()==PLUGIN_SHA256,"Unrecognized official WooCommerce archive")
    args.scratch.mkdir()
    scratch=args.scratch.resolve(strict=True)
    start=time.perf_counter()
    try:
        result=scenario(store,args.plugin.resolve(strict=True),scratch,args.parents,args.browser)
    finally:
        store.cleanup()
    result["elapsed_seconds"]=round(time.perf_counter()-start,2)
    result["containers_removed"]=True
    with (scratch/"result.json").open("x",encoding="utf8",newline="\n") as dest:
        json.dump(result,dest,indent=2)
        dest.write("\n")
    print(json.dumps({"products":result["catalog_products"],"variations":result["catalog_variations"],
                      "orders":len(result["orders"]),"browser_views":len(result["browser"]),
                      "elapsed":result["elapsed_seconds"]}))


if __name__=="__main__":
    main()
