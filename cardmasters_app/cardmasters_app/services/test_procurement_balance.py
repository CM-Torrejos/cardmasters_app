from dataclasses import replace
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

import frappe

from . import procurement_balance as balances
from .procurement_items import apply_order_suggestions


class TestProcurementBalance(TestCase):
	def setUp(self):
		self.key = ("Sales Order Item", "chocolate")
		self.balance = balances.Balance(250, "SO", 1, "Nos", "<Chocolate>", 125, {"SECRET": 50})
		self.before = {self.key: self.balance}
		retail = patch.object(balances, "is_retail", side_effect=lambda code: code == "NRM")
		retail.start()
		self.addCleanup(retail.stop)

	def test_direct_and_committed_receipts(self):
		self.assertEqual(self.balance.available, 75)
		fulfilled = replace(self.balance, received=175, orders={})
		self.assertEqual(fulfilled.available, 75)
		for qty, available, excess in [(50, 25, 0), (100, 0, 25), (-10, 85, 0)]:
			after = balances.project(self.before, {self.key: qty}, "Purchase Receipt")
			self.assertEqual((after[self.key].available, after[self.key].excess), (available, excess))
		self.assertEqual(self.balance.received, 125)

	def test_linked_requests_share_one_balance(self):
		rows = [
			frappe._dict(doctype="Material Request Item", item_code="NRM", name=name,
				sales_order_item="chocolate", stock_qty=60, ordered_qty=10)
			for name in ("a", "b")
		]
		rows.append(frappe._dict(doctype="Material Request Item", item_code="NRM", name="c"))
		rows.append(frappe._dict(doctype="Material Request Item", item_code="RM", name="d"))
		independent = ("Material Request Item", "c")
		with patch.object(balances, "load_balances", return_value={
			**self.before, independent: balances.Balance(10, "MR", 3, "Nos", received=4)
		}) as read:
			self.assertEqual(balances.suggestions(SimpleNamespace(items=rows)), {"a": 50, "b": 25, "c": 6})
			read.assert_called_once_with({self.key, independent})

	def test_draft_combines_rows_and_excludes_previous_version(self):
		def line(qty):
			return frappe._dict(item_code="NRM", sales_order_item="chocolate", stock_qty=qty)

		doc = SimpleNamespace(doctype="Purchase Order", items=[line(40), line(45)],
			get=lambda key: None, get_doc_before_save=lambda: None)
		with patch.object(balances, "load_balances", side_effect=lambda keys: {
			key: self.before[key] for key in keys
		}), patch.object(balances, "warn_increases") as warn:
			balances.warn_draft(doc)
			self.assertEqual(warn.call_args.args[1][self.key].excess, 10)
			doc.get_doc_before_save = lambda: doc
			balances.warn_draft(doc)
			self.assertEqual(warn.call_args.args[1], {})
		self.assertEqual(self.balance.orders, {"SECRET": 50})

	def test_advisory_only_when_worse_and_hides_restricted_orders(self):
		after = {self.key: replace(self.balance, received=225)}
		with patch.object(frappe, "has_permission", return_value=False), patch.object(frappe, "msgprint") as show:
			balances.warn_increases(after, after)
			balances.warn_increases(after, self.before)
			show.assert_not_called()
			balances.warn_increases(self.before, after)
			show.assert_called_once()
			message = show.call_args.args[0]
			self.assertIn("&lt;Chocolate&gt;", message)
			self.assertNotIn("SECRET", message)
			self.assertIn("excess 25", message)

	def test_mapping_keeps_distinct_lines_and_native_source_values(self):
		rows = [frappe._dict(doctype="Sales Order Item", name=name, item_code="NRM",
			stock_qty=250, ordered_qty=0) for name in ("chocolate", "coffee")]
		source = SimpleNamespace(doctype="Sales Order", items=rows)
		mapping = dict(doctype="Purchase Order Item", condition=lambda row: row.stock_qty > row.ordered_qty,
			postprocess=lambda row, target, parent: row.stock_qty - row.ordered_qty)
		with patch.object(balances, "load_balances", return_value={
			**self.before, ("Sales Order Item", "coffee"): replace(self.balance, received=200)
		}):
			apply_order_suggestions(None, None, source, {"Sales Order Item": mapping})
		self.assertTrue(mapping["condition"](rows[0]))
		self.assertFalse(mapping["condition"](rows[1]))
		self.assertEqual(mapping["postprocess"](rows[0], None, None), 75)
		self.assertEqual(rows[0].ordered_qty, 0)
