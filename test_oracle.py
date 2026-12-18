import copy
import unittest

from oracle import compare, fixture, keyed, storefront_expected, verify_orders


def baseline():
    catalog = [
        [200 + i, 100 + i // 4, key, net, net, stock, "instock"]
        for i, (key, (net, stock)) in enumerate(fixture(2).items())
    ]
    return {
        "catalog": catalog,
        "control": {"id": 90, "stock": 30},
        "variant_id": 200,
        "rate": "5.0000",
        "media": {"id": 4, "basename": "fjord-lamp.jpg", "sha256": "lamp", "control_id": 77, "control_sha256": "vase"},
    }


def order(id_, product, sku, quantity, net, tax):
    return {"id": id_, "line_id": id_ * 2, "product_id": product, "sku": sku, "qty": quantity,
            "reduced": quantity, "net": net, "tax": tax, "gross": net + tax, "status": "processing"}


class IndependentControls(unittest.TestCase):
    def setUp(self):
        self.start = baseline()
        self.after = copy.deepcopy(self.start)
        self.after["control"]["stock"] = 25
        self.after["catalog"][0][5] -= 1
        self.after["orders"] = {
            "incoming-A": order(101, 90, "CR-0001", 2, 3980, 0),
            "incoming-B": order(105, 200, "SF-0000-MD", 1, 5125, 423),
            "incoming-C": order(107, 90, "CR-0001", 3, 5970, 0),
        }

    def test_actual_affected_sale_stock_kept(self):
        self.assertEqual(compare(self.after, self.start, 2, 4, "restored")["variations"], 8)
        self.after["catalog"][0][5] += 1
        with self.assertRaisesRegex(ValueError, "SF-0000-MD"):
            compare(self.after, self.start, 2, 4, "restored")

    def test_swapped_prices_keep_total_but_fail(self):
        one, two = self.after["catalog"][:2]
        one[3:5], two[3:5] = two[3:5], one[3:5]
        self.assertEqual(sum(row[3] for row in self.after["catalog"]), sum(row[3] for row in self.start["catalog"]))
        with self.assertRaisesRegex(ValueError, "catalog mismatch"):
            compare(self.after, self.start, 2, 4, "restored")

    def test_same_filename_changed_bytes_fail(self):
        self.after["media"]["sha256"] = "vase"
        with self.assertRaisesRegex(ValueError, "Wrong media bytes"):
            compare(self.after, self.start, 2, 4, "restored")

    def test_rewound_unrelated_stock_fails(self):
        self.after["control"]["stock"] = 30
        with self.assertRaisesRegex(ValueError, "Unrelated product"):
            compare(self.after, self.start, 2, 4, "restored")

    def test_variation_identity_drift_fails(self):
        self.after["catalog"][0][0] = 100000
        with self.assertRaisesRegex(ValueError, "catalog mismatch"):
            compare(self.after, self.start, 2, 4, "restored")

    def test_duplicate_native_variation_id_fails(self):
        self.after["catalog"][1][0] = self.after["catalog"][0][0]
        with self.assertRaisesRegex(ValueError, "Reused native variation ID"):
            keyed(self.after)

    def test_orders_validate_exact_sales_and_linked_quantity(self):
        self.assertEqual(sum(item["gross"] for item in verify_orders(self.after, 3).values()), 15498)
        self.after["orders"]["incoming-B"]["product_id"] = 90
        with self.assertRaisesRegex(ValueError, "product link"):
            verify_orders(self.after, 3)

    def test_same_gross_wrong_tax_fails(self):
        row = self.after["orders"]["incoming-B"]
        row["net"] += 1
        row["tax"] -= 1
        with self.assertRaisesRegex(ValueError, "Wrong quantity, tax"):
            verify_orders(self.after, 3)

    def test_replay_duplicate_id_fails(self):
        self.after["orders"]["incoming-C"]["id"] = self.after["orders"]["incoming-A"]["id"]
        with self.assertRaisesRegex(ValueError, "identity collision"):
            verify_orders(self.after, 3)

    def test_invalid_report_stage_fails(self):
        with self.assertRaisesRegex(ValueError, "Unknown storefront stage"):
            storefront_expected("pretend")


if __name__ == "__main__":
    unittest.main()
