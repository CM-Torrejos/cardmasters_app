from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import MagicMock, patch

from cardmasters_app import hooks
from cardmasters_app.cardmasters_app.services.batch_handler import (
	assign_procurement_batches,
	resolve_material_request_batch,
	set_batch_no_for_fg_on_manufacture_entry,
	set_batch_no_for_delivery_note,
)


class TestSetBatchNoForFinishedGoods(TestCase):
	def setUp(self):
		self.get_doc = self.enterContext(patch("frappe.get_doc"))
		self.wo = self.get_doc.return_value
		self.wo.production_item = "FG"
		self.wo.get.side_effect = {"custom_batch": "A"}.get
		self.enterContext(patch("frappe.throw", side_effect=ValueError))
		self.doc = SimpleNamespace(
			custom_batched=1, purpose="Manufacture", stock_entry_type="Manufacture",
			work_order="WO", items=[],
		)

	def row(self, **overrides):
		values = dict(
			idx=len(self.doc.items) + 1, item_code="FG", is_finished_item=1, is_scrap_item=0,
			s_warehouse=None, t_warehouse="Store", batch_no=None, serial_and_batch_bundle=None,
		)
		row = SimpleNamespace(db_set=MagicMock(), **(values | overrides))
		self.doc.items.append(row)
		return row

	def assign(self):
		set_batch_no_for_fg_on_manufacture_entry(self.doc, "validate")

	def test_validate_hook_covers_draft_save_and_direct_submit(self):
		handler = set_batch_no_for_fg_on_manufacture_entry
		self.assertIn(f"{handler.__module__}.{handler.__name__}", hooks.doc_events["Stock Entry"]["validate"])

	def test_only_finished_outputs_receive_work_order_batch(self):
		self.row(s_warehouse="WIP", t_warehouse=None, is_finished_item=0, batch_no="B")
		self.row(s_warehouse="WIP", batch_no="C")
		self.row(is_finished_item=0, batch_no="D")
		self.row(is_scrap_item=1, batch_no="E")
		self.row(item_code="OTHER", batch_no="F")
		self.row()
		self.row()
		self.assign()
		self.assertEqual([r.batch_no for r in self.doc.items], ["B", "C", "D", "E", "F", "A", "A"])
		for row in self.doc.items:
			row.db_set.assert_not_called()

	def test_transfers_preserve_source_batch_and_need_no_output(self):
		row = self.row(s_warehouse="Store", t_warehouse="WIP", is_finished_item=0, batch_no="B")
		for purpose in ("Material Transfer for Manufacture", "Material Transfer"):
			self.doc.purpose = self.doc.stock_entry_type = purpose
			self.assign()
			self.assertEqual(row.batch_no, "B")
		self.get_doc.assert_not_called()

	def test_repack_uses_its_work_order(self):
		self.doc.purpose = self.doc.stock_entry_type = "Repack"
		self.doc.custom_work_order_for_repack = "REPACK-WO"
		source = self.row(s_warehouse="WIP", t_warehouse=None, is_finished_item=0, batch_no="B")
		output = self.row()
		self.assign()
		self.get_doc.assert_called_once_with("Work Order", "REPACK-WO")
		self.assertEqual((source.batch_no, output.batch_no), ("B", "A"))

	def test_no_matching_output(self):
		self.row(is_finished_item=0, s_warehouse="WIP", t_warehouse=None)
		with self.assertRaises(ValueError):
			self.assign()

	def test_unbatched_and_make_to_stock_skip_assignment(self):
		row = self.row(batch_no="Manual")
		self.doc.custom_batched = 0
		self.assign()
		self.get_doc.assert_not_called()
		self.doc.custom_batched = 1
		self.wo.get.side_effect = {"custom_production_type": "Make to Stock"}.get
		self.assign()
		self.assertEqual(row.batch_no, "Manual")

	@patch("frappe.get_all")
	def test_preserve_matching_bundle_and_reject_conflicting_allocations(self, get_all):
		self.row(s_warehouse="WIP", t_warehouse=None, is_finished_item=0, serial_and_batch_bundle="IN")
		output = self.row(serial_and_batch_bundle="OUT")
		get_all.return_value = ["A"]
		self.assign()
		get_all.assert_called_once_with("Serial and Batch Entry", filters={"parent": "OUT"}, pluck="batch_no")
		self.assertIsNone(output.batch_no)
		for batches in ([], ["B"], ["A", "B"]):
			get_all.return_value = batches
			with self.assertRaises(ValueError):
				self.assign()


class TestSetBatchNoForDeliveryNote(TestCase):
	def test_unchecked_batched_preserves_manual_batch_numbers(self):
		row = MagicMock()
		row.batch_no = "MANUAL-BATCH"
		delivery_note = MagicMock(items=[row])
		delivery_note.get.side_effect = {
			"is_return": 0,
			"custom_batched": 0,
		}.get

		set_batch_no_for_delivery_note(delivery_note, "validate")

		self.assertEqual(row.batch_no, "MANUAL-BATCH")
		row.set.assert_not_called()
		row.db_set.assert_not_called()


class TestResolveMaterialRequestBatch(TestCase):
	@patch("cardmasters_app.cardmasters_app.services.batch_handler._has_field", return_value=True)
	@patch("cardmasters_app.cardmasters_app.services.batch_handler.frappe.get_all")
	def test_prefers_linked_work_order_batch(self, get_all, _has_field):
		get_all.return_value = [MagicMock(custom_batch="MR-BATCH-0001")]

		result = resolve_material_request_batch("MAT-MR-0001", "MRI-0001", "FG-ITEM")

		self.assertEqual(result, "MR-BATCH-0001")
		get_all.assert_called_once_with(
			"Work Order",
			filters={
				"material_request": "MAT-MR-0001",
				"material_request_item": "MRI-0001",
				"production_item": "FG-ITEM",
				"docstatus": ["<", 2],
				"custom_batch": ["!=", ""],
			},
			fields=["custom_batch"],
			order_by="creation asc",
			limit=1,
		)

	@patch("cardmasters_app.cardmasters_app.services.batch_handler._has_field", return_value=True)
	@patch("cardmasters_app.cardmasters_app.services.batch_handler.frappe")
	def test_falls_back_to_canonical_batch_name(self, frappe_mock, _has_field):
		frappe_mock.get_all.return_value = []
		frappe_mock.db.get_value.return_value = "MAT-MR-0001_MRI-0001"

		result = resolve_material_request_batch("MAT-MR-0001", "MRI-0001", "FG-ITEM")

		self.assertEqual(result, "MAT-MR-0001_MRI-0001")
		frappe_mock.db.get_value.assert_called_once_with(
			"Batch",
			"MAT-MR-0001_MRI-0001",
			"name",
		)

class TestProcurementReceiptBatches(TestCase):
	@patch("cardmasters_app.cardmasters_app.services.batch_handler.procurement_batch")
	@patch("cardmasters_app.cardmasters_app.services.batch_handler.frappe")
	def test_repeated_item_maps_by_purchase_order_line(self, frappe_mock, procurement_batch):
		frappe_mock.get_cached_value.return_value = 1
		def lookup(doctype, filters, fields, as_dict):
			self.assertEqual(doctype, "Purchase Order Item")
			self.assertEqual(filters["parent"], "PO-1")
			return SimpleNamespace(sales_order="SO-1", sales_order_item="SOI-" + filters["name"])

		frappe_mock.db.get_value.side_effect = lookup
		procurement_batch.side_effect = lambda order, detail, item, create: f"{order}_{detail}"
		rows = []
		for line in ("A", "B", "A"):
			row = MagicMock(item_code="SERVICE", purchase_order="PO-1", purchase_order_item=line,
				batch_no=None, serial_and_batch_bundle=None, rejected_serial_and_batch_bundle=None)
			row.get.return_value = None
			rows.append(row)
		assign_procurement_batches(SimpleNamespace(doctype="Purchase Receipt", is_return=0, items=rows))
		for row in rows:
			self.assertEqual(row.sales_order, "SO-1")
			self.assertEqual(row.sales_order_item, "SOI-" + row.purchase_order_item)
			self.assertEqual(row.batch_no, "SO-1_SOI-" + row.purchase_order_item)
			self.assertEqual(row.use_serial_batch_fields, 1)
