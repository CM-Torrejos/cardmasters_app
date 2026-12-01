from unittest import TestCase
from unittest.mock import MagicMock, patch

import frappe

from cardmasters_app import hooks
from cardmasters_app.cardmasters_app.api.stock_entry_sources import enforce_source_batches


MODULE = "cardmasters_app.cardmasters_app.api.stock_entry_sources"


class TestStockEntrySourceBatches(TestCase):
	def setUp(self):
		self.row = frappe._dict(idx=1, item_code="FG", material_request="MR", material_request_item="ROW",
			s_warehouse="Source", qty=3, conversion_factor=1)
		self.doc = MagicMock(purpose="Material Issue", from_warehouse=None, items=[self.row])
		self.db = self.enterContext(patch(f"{MODULE}.frappe.db", new=MagicMock()))
		self.db.exists.return_value = True
		self.db.get_value.return_value = "FG"
		self.enterContext(patch(f"{MODULE}.frappe.get_cached_value", return_value=1))
		self.resolve = self.enterContext(patch(f"{MODULE}.resolve_material_request_batch", return_value="B"))
		self.enterContext(patch(f"{MODULE}._", side_effect=lambda msg: msg))
		self.enterContext(patch("frappe.throw", side_effect=frappe.ValidationError))

	def test_draft_and_amendment_restore_exact_batch(self):
		for amendment in (None, "STE-1"):
			self.doc.amended_from = amendment
			self.row.batch_no = None
			enforce_source_batches(self.doc)
			self.assertEqual((self.row.batch_no, self.row.use_serial_batch_fields), ("B", 1))
			self.assertEqual(self.row.s_warehouse, "Source")

	def test_explicit_wrong_batch_or_unresolved_source_is_blocked(self):
		self.row.batch_no = "Other"
		with self.assertRaises(frappe.ValidationError):
			enforce_source_batches(self.doc)
		self.row.batch_no = None
		self.resolve.return_value = None
		with self.assertRaises(frappe.ValidationError):
			enforce_source_batches(self.doc)

	def test_missing_request_row_is_blocked(self):
		self.row.material_request_item = None
		with self.assertRaises(frappe.ValidationError):
			enforce_source_batches(self.doc)

	def test_bundle_cannot_switch_batches_or_pick_up_shortfall(self):
		self.row.serial_and_batch_bundle = "Bundle"
		with patch(f"{MODULE}.bundle_quantities", return_value={"B": 3}) as allocation:
			enforce_source_batches(self.doc)
			for wrong in ({"Other": 3}, {"B": 2}, {}):
				allocation.return_value = wrong
				with self.assertRaises(frappe.ValidationError):
					enforce_source_batches(self.doc)

	def test_purchase_receipt_and_inward_request_keep_native_selection(self):
		self.doc.purpose = "Material Receipt"
		enforce_source_batches(self.doc)
		self.doc.purpose = "Material Transfer"
		self.row.material_request = self.row.material_request_item = None
		self.row.reference_purchase_receipt = "PR"
		enforce_source_batches(self.doc)
		self.resolve.assert_not_called()

	def test_distinct_receipt_rows_with_same_item_keep_their_batches(self):
		self.row.material_request = self.row.material_request_item = None
		self.row.custom_subcontracting_receipt = "SCR"
		self.row.custom_subcontracting_receipt_item = "A"
		second = frappe._dict(self.row, custom_subcontracting_receipt_item="B")
		self.doc.items = [self.row, second]
		self.db.get_value.side_effect = [
			frappe._dict(batch_no=batch, qty=3, conversion_factor=1) for batch in ("First", "Second")
		]
		enforce_source_batches(self.doc)
		self.assertEqual([r.batch_no for r in self.doc.items], ["First", "Second"])

	def test_split_receipt_amendment_restores_original_allocation(self):
		self.row.material_request = self.row.material_request_item = None
		self.row.update(custom_subcontracting_receipt="SCR", custom_subcontracting_receipt_item="SCRI",
			custom_receipt_batch_no="Second")
		self.db.get_value.return_value = frappe._dict(qty=6, serial_and_batch_bundle="Original")
		with patch(f"{MODULE}.bundle_quantities", return_value={"First": 3, "Second": 3}):
			enforce_source_batches(self.doc)
			self.assertEqual(self.row.batch_no, "Second")
			self.row.batch_no = "First"
			with self.assertRaises(frappe.ValidationError):
				enforce_source_batches(self.doc)

	def test_insufficient_batch_stock_blocks_posting_even_for_split_rows(self):
		self.doc.items.append(frappe._dict(self.row))
		self.db.get_single_value.return_value = 0
		with patch(f"{MODULE}.get_batch_qty", return_value=5):
			with self.assertRaises(frappe.ValidationError):
				enforce_source_batches(self.doc, "before_submit")

	def test_unposted_bundle_rejected_at_final_check(self):
		with self.assertRaises(frappe.ValidationError):
			enforce_source_batches(self.doc, "on_submit")

	def test_registered_before_and_after_native_bundle_creation(self):
		for event in ("before_validate", "before_submit", "on_submit"):
			self.assertIn(f"{MODULE}.enforce_source_batches", hooks.doc_events["Stock Entry"][event])
