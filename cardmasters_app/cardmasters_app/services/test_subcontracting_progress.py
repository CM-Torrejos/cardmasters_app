from unittest import TestCase
from unittest.mock import Mock, patch

import frappe

from . import subcontracting_progress as progress


def line(qty, received, parent="A", status="Open"):
	return frappe._dict(purchase_order_item=parent, qty=qty, accepted_qty=received, status=status)


class TestSubcontractingProgress(TestCase):
	def setUp(self):
		self.commitments = [frappe._dict(name="A", fg_item_qty=20)]
		self.wo = frappe._dict(name="WO", docstatus=1, qty=10, is_new=Mock(return_value=False))
		self.wo.operations = [
			frappe._dict(operation="Outsourcing", is_subcontracting_operation=0, custom_progress="On Hold"),
			frappe._dict(operation="Outsourcing", is_subcontracting_operation=1, custom_progress="Done"),
			frappe._dict(operation="Assembly", is_subcontracting_operation=1, custom_progress="In Progress"),
		]
		self.enterContext(patch("frappe.get_cached_value", side_effect=lambda dt, name, field: name == "Outsourcing"))

	def test_split_coverage_and_independent_quantities(self):
		for lines, expected in [
			([], "In Progress"),
			([line(8, 8)], "In Progress"),
			([line(8, 20)], "In Progress"),
			([line(8, 9), line(12, 11)], "In Progress"),
			([line(8, 8), line(12, 12)], "Done"),
			([line(8, 8), line(12, 12, "B")], "In Progress"),
			([line(20, 20), line(1, 0, "B")], "In Progress"),
		]:
			with self.subTest(lines=lines):
				self.assertEqual(progress.outsourcing_status(self.commitments, lines), expected)

	def test_closing_unallocated_remainder_keeps_active_subcontracts(self):
		self.assertEqual(progress.outsourcing_status([], []), "Not Started")
		self.assertEqual(progress.outsourcing_status([], [line(8, 7)]), "In Progress")
		self.assertEqual(progress.outsourcing_status([], [line(8, 8)]), "Done")
		self.assertEqual(progress.outsourcing_status([], [line(8, 0, status="Closed")]), "Not Started")

	def test_master_flags_and_reversals(self):
		with patch.object(progress, "received_progress", side_effect=["Done", "Done", "In Progress"]):
			self.assertTrue(progress.apply_received_progress(self.wo))
			self.assertEqual([r.custom_progress for r in self.wo.operations], ["Done", "Done", "In Progress"])
			self.assertFalse(progress.apply_received_progress(self.wo))
			self.assertTrue(progress.apply_received_progress(self.wo))
			self.assertEqual([r.custom_progress for r in self.wo.operations], ["In Progress"] * 3)

	def test_no_draft_order_effect_or_redundant_save(self):
		po = frappe._dict(doctype="Purchase Order", custom_work_order="WO", docstatus=0)
		self.wo.save = Mock()
		with patch.object(frappe, "get_doc", return_value=self.wo) as get, patch.object(
			progress, "received_progress", return_value="Done"
		):
			progress.refresh_linked_progress(po)
			get.assert_not_called()
			po.docstatus = 1
			progress.refresh_linked_progress(po)
			progress.refresh_linked_progress(po)
			self.wo.save.assert_called_once_with(ignore_permissions=True)

	def test_locks_are_deduplicated_and_ordered(self):
		doc = Mock(doctype="Subcontracting Receipt", docstatus=1, company="C")
		doc.items = [frappe._dict(subcontracting_order=name) for name in ("one", "two", "three")]
		with patch.object(frappe, "get_all", return_value=[
			frappe._dict(custom_work_order=name) for name in ("B", "A", "B")
		]), patch.object(frappe.db, "get_value", return_value=frappe._dict(company="C", docstatus=1)) as lock:
			progress.lock_work_orders(doc)
			self.assertEqual([call.args[1] for call in lock.call_args_list], ["A", "B"])
			self.assertTrue(all(call.kwargs["for_update"] for call in lock.call_args_list))

	def test_required_link_and_inheritance(self):
		doc = frappe._dict(doctype="Purchase Order", is_subcontracted=1, company="C")
		with patch.object(frappe, "throw", side_effect=frappe.ValidationError), patch.object(
			frappe.db, "get_value"
		) as get:
			with self.assertRaises(frappe.ValidationError):
				progress.validate_source_work_order(doc)
			doc.custom_work_order = "WO"
			for company, status in [("Other", 1), ("C", 2)]:
				get.return_value = frappe._dict(company=company, docstatus=status)
				with self.assertRaises(frappe.ValidationError):
					progress.validate_source_work_order(doc)
			doc.doctype = "Subcontracting Order"
			doc.purchase_order = "PO"
			get.return_value = "different"
			with self.assertRaises(frappe.ValidationError):
				progress.validate_source_work_order(doc)
			doc.custom_work_order = None
			get.side_effect = ["WO", frappe._dict(company="C", docstatus=0)]
			progress.validate_source_work_order(doc)
			self.assertEqual(doc.custom_work_order, "WO")


class TestSubcontractReturns(TestCase):
	def test_source_consumption_follows_exact_accepted_line(self):
		from ..overrides.subcontracting_receipt import return_inputs

		original = Mock()
		original.items = [
			frappe._dict(name=name, subcontracting_order_item=name, qty=20, rejected_qty=2,
				rejected_warehouse="Rejected") for name in ("A", "B")
		]
		# Only B used our stock, and only half the generic BOM quantity.
		material = frappe._dict(reference_name="B", consumed_qty=10)
		original.supplied_items = [material]
		rows = [
			frappe._dict(subcontracting_receipt_item=name, subcontracting_order_item=name, qty=qty,
				warehouse=warehouse) for name, qty, warehouse in [
					("A", -20, "Accepted"), ("B", -2, "Rejected"), ("B", -8, "Accepted")
				]
		]
		self.assertEqual(list(return_inputs(original, rows)), [(rows[2], material, -4)])

	def test_wrong_original_line_cannot_restore_inputs(self):
		from ..overrides.subcontracting_receipt import return_inputs

		original = Mock()
		original.items = [frappe._dict(name="A", subcontracting_order_item="first")]
		original.supplied_items = []
		row = frappe._dict(subcontracting_receipt_item="A", subcontracting_order_item="other")
		with patch.object(frappe, "throw", side_effect=frappe.ValidationError), self.assertRaises(frappe.ValidationError):
			list(return_inputs(original, [row]))

	def test_return_valuation_uses_the_correct_original_bundle(self):
		from ..overrides.serial_and_batch_bundle import CustomSerialAndBatchBundle

		source = frappe._dict(serial_and_batch_bundle="accepted", rejected_serial_and_batch_bundle="rejected",
			rejected_warehouse="Damages")
		for warehouse, bundle, rate in [("Stores", "accepted", 12), ("Damages", "rejected", 0)]:
			doc = frappe._dict(voucher_type="Subcontracting Receipt", voucher_detail_no="return-row",
				warehouse=warehouse, item_code="Outsource")
			with patch.object(frappe.db, "get_value", side_effect=["original-row", source]), patch.object(
				frappe, "get_all", return_value=[frappe._dict(batch_no="batch", incoming_rate=rate)]
			) as entries:
				values = CustomSerialAndBatchBundle.get_valuation_rate_for_return_entry(doc, "original")
				self.assertEqual(entries.call_args.kwargs["filters"], {"parent": bundle, "docstatus": 1})
				self.assertEqual(values["batches"], {"batch": rate})

	def test_other_return_valuations_are_native(self):
		from ..overrides.serial_and_batch_bundle import CustomSerialAndBatchBundle, SerialandBatchBundle

		doc = object.__new__(CustomSerialAndBatchBundle)
		doc.voucher_type = "Purchase Receipt"
		with patch.object(SerialandBatchBundle, "get_valuation_rate_for_return_entry") as native:
			self.assertIs(doc.get_valuation_rate_for_return_entry("PR"), native.return_value)
			native.assert_called_once_with("PR")
