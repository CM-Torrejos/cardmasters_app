from decimal import Decimal
from unittest import TestCase
from unittest.mock import MagicMock, patch

import frappe

from cardmasters_app.cardmasters_app.doctype.balay.balay import (
	Balay, before_cancel_generated_transfer, validate_generated_transfer,
)


class TestBalay(TestCase):
	def setUp(self):
		self.precision = patch.object(Balay, "quantity_precision", return_value=3)
		self.precision.start()
		self.addCleanup(self.precision.stop)
		self.throw = patch("frappe.throw", side_effect=frappe.ValidationError)
		self.throw.start()
		self.addCleanup(self.throw.stop)
		# Posting tests mock the DB; keep numeric rounding independent of those mocks.
		original_settings = frappe.get_system_settings
		settings = patch("frappe.get_system_settings", side_effect=lambda key, *args, **kwargs:
			"Commercial Rounding" if key == "rounding_method" else original_settings(key, *args, **kwargs))
		settings.start()
		self.addCleanup(settings.stop)

	def doc(self, quantity, rows):
		return frappe.get_doc({"doctype": "Balay", "planned_balay_qty": quantity,
			"work_orders": [{"work_order": name, "net_print_qty": qty} for name, qty in rows]})

	def test_proportional_allocation_and_duplicate_work_orders(self):
		doc = self.doc(100, [("WO-A", 25), ("WO-B", 30), ("WO-A", 25)])
		doc.calculate_allocation(strict=True)
		self.assertEqual(doc.allowance_qty, 20)
		self.assertEqual([row.balay_qty for row in doc.work_orders], [31.25, 37.5, 31.25])

	def test_rounding_reconciles_in_stock_precision(self):
		doc = self.doc(1, [("A", .1), ("B", .1), ("C", .1)])
		doc.calculate_allocation(strict=True)
		self.assertEqual(sum(Decimal(str(row.balay_qty)) for row in doc.work_orders), Decimal(1))
		self.assertEqual([row.allocated_allowance_qty for row in doc.work_orders], [.234, .233, .233])

	def test_incomplete_drafts_and_invalid_submission(self):
		for quantity, rows in [(None, []), (10, [(None, 0)]), (10, [("A", 12)]), (10, [("A", -1)])]:
			with self.subTest(quantity=quantity, rows=rows):
				doc = self.doc(quantity, rows)
				doc.calculate_allocation()
				with self.assertRaises(frappe.ValidationError):
					doc.calculate_allocation(strict=True)

	def test_zero_allowance(self):
		doc = self.doc(80, [("A", 50), ("B", 30)])
		doc.calculate_allocation(strict=True)
		self.assertEqual(doc.allowance_qty, 0)
		self.assertEqual([row.balay_qty for row in doc.work_orders], [50, 30])

	def test_nonfinite_quantities_rejected(self):
		for quantity in (float("nan"), float("inf")):
			with self.assertRaises(frappe.ValidationError):
				self.doc(quantity, [("A", 1)]).calculate_allocation()

	def test_submission_requires_full_manufacture_to_block_but_cancellation_blocks_any(self):
		doc = self.doc(10, [("A", 5)])
		doc.company = "Company"
		doc.wip_warehouse = "WIP"
		wo = frappe._dict(name="A", qty=2, docstatus=1, status="In Process", company="Company",
			wip_warehouse="WIP", skip_transfer=0, transfer_material_against="Work Order")
		wo.check_permission = MagicMock()
		with patch("frappe.get_doc", return_value=wo), patch("frappe.db", new=MagicMock()) as db:
			for quantities, blocked in [([1], False), ([2], True), ([1, 1], True)]:
				db.sql.return_value = [frappe._dict(fg_completed_qty=qty) for qty in quantities]
				for submission in (True, False):
					if blocked or not submission:
						with self.assertRaises(frappe.ValidationError):
							doc.get_work_orders(for_submission=submission)
					else:
						self.assertEqual(list(doc.get_work_orders(for_submission=submission)), ["A"])
				self.assertIn("docstatus in (0, 1)", db.sql.call_args.args[0])

	def test_generated_transfers_cannot_be_edited_or_cancelled_independently(self):
		doc = frappe._dict(custom_balay="WD-1", flags=frappe._dict())
		with self.assertRaises(frappe.ValidationError):
			validate_generated_transfer(doc)
		with self.assertRaises(frappe.ValidationError):
			before_cancel_generated_transfer(doc)
		doc.flags.balay_creation = "WD-1"
		validate_generated_transfer(doc)
		doc.flags.balay_cancellation = "WD-1"
		before_cancel_generated_transfer(doc)
		self.assertIn("Balay Work Order", doc.ignore_linked_doctypes)

	def test_closed_unsubmitted_and_incompatible_work_orders_rejected(self):
		doc = self.doc(10, [("A", 5)])
		doc.company = "Company"
		doc.wip_warehouse = "WIP"
		base = dict(name="A", qty=2, docstatus=1, status="In Process", company="Company",
			wip_warehouse="WIP", skip_transfer=0, transfer_material_against="Work Order")
		for change in ({"docstatus": 0}, {"status": "Stopped"}, {"status": "Closed"},
			{"company": "Other"}, {"wip_warehouse": "Other"}, {"skip_transfer": 1},
			{"transfer_material_against": "Job Card"}):
			wo = frappe._dict(base | change)
			wo.check_permission = MagicMock()
			with self.subTest(change=change), patch("frappe.get_doc", return_value=wo):
				with self.assertRaises(frappe.ValidationError):
					doc.get_work_orders(for_submission=True)

	def test_quantity_precision_reconciles_header_and_rows(self):
		doc = self.doc(1.00049, [("A", .30049), ("B", .40049)])
		doc.calculate_allocation(strict=True)
		self.assertEqual(doc.planned_balay_qty, 1)
		self.assertEqual(sum(Decimal(str(row.balay_qty)) for row in doc.work_orders), Decimal(1))

	def test_submission_groups_rows_and_uses_zero_bom_qty_for_additional_material(self):
		doc = self.doc(10, [("A", 2), ("A", 3), ("B", 3)])
		doc.name = "WD-TEST"
		doc.item = "Material"
		doc.company = "Company"
		doc.source_warehouse = "Advanced WIP"
		doc.wip_warehouse = "WIP"
		doc.stock_uom = doc.uom = "Inch"
		doc.calculate_allocation(strict=True)
		doc.flags.balay_work_orders = {
			name: frappe._dict(name=name, qty=2, bom_no="BOM", project=None) for name in ("A", "B")
		}
		entries = []

		def new_entry(doctype):
			self.assertEqual(doctype, "Stock Entry")
			entry = MagicMock(name="entry")
			entry.name = f"STE-{len(entries)}"
			entry.get_item_details.return_value = frappe._dict()
			entries.append(entry)
			return entry

		with patch("frappe.new_doc", side_effect=new_entry), patch("frappe.db", new=MagicMock()) as db:
			db.sql.return_value = [(2,)]
			with patch("frappe.model.document.Document.db_set") as db_set:
				doc.on_submit()
				self.assertEqual(db_set.call_count, 6)
		self.assertEqual(len(entries), 4)
		self.assertEqual([entry.append.call_args.args[1].qty for entry in entries], [5, 1.25, 3, .75])
		self.assertEqual([entry.update.call_args.args[0]["custom_balay_component"] for entry in entries],
			["Net Material", "Allowance", "Net Material", "Allowance"])
		for entry in entries:
			self.assertEqual(entry.update.call_args.args[0]["fg_completed_qty"], 0)
			self.assertEqual(entry.update.call_args.args[0]["custom_balay"], doc.name)
			entry.insert.assert_called_once()
			entry.submit.assert_called_once()

	def test_allowance_does_not_advance_bom_quantity_and_zero_allowance_is_skipped(self):
		for total, expected in [(10, [(8, 2, "Net Material"), (2, 0, "Allowance")]),
			(8, [(8, 2, "Net Material")])]:
			with self.subTest(total=total):
				doc = self.doc(total, [("A", 5), ("A", 3)])
				doc.name = "WD-TEST"
				doc.calculate_allocation(strict=True)
				wo = frappe._dict(name="A", qty=2)
				doc.flags.balay_work_orders = {"A": wo}
				with patch("frappe.db", new=MagicMock()) as db, \
					patch.object(doc, "create_transfer", return_value=frappe._dict(name="STE")) as create, \
					patch("frappe.model.document.Document.db_set") as db_set:
					db.sql.return_value = [(0,)]
					doc.on_submit()
					self.assertEqual([call.args[1:] for call in create.call_args_list], expected)
					if total == 8:
						self.assertTrue(any(call.args == ("allowance_stock_entry", None)
							for call in db_set.call_args_list))

	def test_cancellation_includes_allowance_and_accepts_legacy_combined_transfers(self):
		for allowance in (None, "ALLOWANCE"):
			with self.subTest(allowance=allowance):
				doc = self.doc(10, [("A", 8)])
				doc.name = "WD-TEST"
				doc.work_orders[0].stock_entry = "NET"
				doc.work_orders[0].allowance_stock_entry = allowance
				entries = [frappe._dict(name=name, docstatus=1, work_order="A") for name in (allowance, "NET") if name]
				transfers = {entry.name: MagicMock(flags=frappe._dict()) for entry in entries}
				with patch.object(doc, "get_work_orders"), patch("frappe.get_all", return_value=entries), \
					patch("frappe.get_doc", side_effect=lambda dt, name, **kw: transfers[name]):
					doc.before_cancel()
				for entry in transfers.values():
					entry.cancel.assert_called_once()
					self.assertEqual(entry.flags.balay_cancellation, doc.name)

	def test_selected_allocation_preserves_other_orders_through_repeated_updates(self):
		doc = self.doc(750, [("A", 200), ("B", 200), ("C", 200)])
		doc.calculate_allocation(strict=True)
		doc.planned_balay_qty = 800
		for net, allowance in [(200, 100), (220, 80), (300, 0)]:
			doc.work_orders[2].net_print_qty = net
			doc.calculate_allocation(strict=True, selected={"C"})
			self.assertEqual([r.allocated_allowance_qty for r in doc.work_orders], [50, 50, allowance])
			self.assertEqual([r.balay_qty for r in doc.work_orders], [250, 250, 300])
		doc.work_orders[2].net_print_qty = 301
		with self.assertRaises(frappe.ValidationError):
			doc.calculate_allocation(strict=True, selected={"C"})
