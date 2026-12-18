"""Independent keyed expectations for the fictional catalog, sales and restoration."""
from decimal import Decimal, ROUND_HALF_UP
from hashlib import sha256
import json

SUFFIXES=("MD","MT","SD","ST")
FOCUS="SF-0000-MD"
CONTROL="CR-0001"


def fixture(parents):
    answer={}
    for i in range(parents):
        for ix, suffix in enumerate(SUFFIXES):
            key=f"SF-{i:04d}-{suffix}"
            answer[key]=(4200+i%53*31+ix*275,20+(7*i+2*ix)%13)
    return answer


def tax(cents, percentage):
    return int((Decimal(cents)*Decimal(percentage)/100).quantize(Decimal('1'),rounding=ROUND_HALF_UP))


def insist(condition,message):
    if not condition: raise ValueError(message)


def keyed(snapshot):
    answer={}
    for object_id,parent_id,sku,regular,current,quantity,stock_state in snapshot["catalog"]:
        insist(sku not in answer and regular==current and stock_state=="instock","Invalid keyed catalog row")
        answer[sku]=(object_id,parent_id,regular,quantity)
    insist(len({row[0] for row in answer.values()})==len(answer),"Reused native variation ID")
    return answer


def compare(snapshot,baseline,parents,changed,stage):
    expected=fixture(parents)
    actual=keyed(snapshot)
    ids={sku:row[:2] for sku,row in keyed(baseline).items()}
    selected=set(sorted(expected)[:changed])
    sold=1 if stage in ("broken","restored") else 0
    if stage=="baseline" or stage=="staged":
        control_sold=0
    else:
        control_sold=2 if stage=="broken" else 5
    for sku,(price,stock) in expected.items():
        if stage in ("staged","broken") and sku in selected:
            price+=925
            stock-=3
        if sku==FOCUS:
            stock-=sold
        if actual.get(sku)!=(*ids[sku],price,stock):
            raise ValueError(f"{stage}: catalog mismatch for {sku}: {actual.get(sku)}")
    insist(len(actual)==len(expected),"Unexpected extra catalog variation")
    insist(snapshot["control"] == {"id":baseline["control"]["id"],"stock":30-control_sold},
           "Unrelated product was rewound or changed by catalog fields")
    expected_rate="8.2500" if stage in ("staged","broken") else "5.0000"
    insist(snapshot["rate"]==expected_rate,"Tax rate is wrong")
    media=snapshot["media"]
    base=baseline["media"]
    insist(all(media[field]==base[field] for field in ("id","basename","control_id","control_sha256")),
           "Media identifiers, filename or control file changed")
    hash_expected=base["control_sha256"] if stage in ("staged","broken") else base["sha256"]
    insist(media["sha256"]==hash_expected,"Wrong media bytes behind the original filename")
    return {"variations":len(actual),"stock":sum(row[3] for row in actual.values()),
            "sha256":sha256(json.dumps(actual,sort_keys=True,separators=(',',':')).encode('ascii')).hexdigest(),
            "rate":snapshot["rate"],"media":media,"control":snapshot["control"]}


def verify_orders(snapshot,count):
    expected={
        "incoming-A":(CONTROL,2,3980,0),
        "incoming-B":(FOCUS,1,5125,tax(5125,"8.25")),
        "incoming-C":(CONTROL,3,5970,0),
    }
    orders=snapshot["orders"] or {}
    insist(list(orders)==list(expected)[:count],"Order ledger no longer has the exact fixture keys")
    insist(len({row["id"] for row in orders.values()})==count and len({row["line_id"] for row in orders.values()})==count,
           "Order or order-line identity collision")
    for key,row in orders.items():
        sku, quantity, net, duties=expected[key]
        product=snapshot["variant_id"] if sku==FOCUS else snapshot["control"]["id"]
        insist((row["sku"],row["qty"],row["net"],row["tax"],row["gross"],row["status"],row["reduced"],row["product_id"])
               ==(sku,quantity,net,duties,net+duties,"processing",quantity,product),
               f"Wrong quantity, tax, native status or product link in {key}: {row}")
    return orders


def storefront_expected(stage):
    if stage == "before": return {"price":"$44.10","stock":"20 in stock"}
    if stage == "broken": return {"price":"$55.48","stock":"16 in stock"}
    if stage == "restored": return {"price":"$44.10","stock":"19 in stock"}
    raise ValueError("Unknown storefront stage")
