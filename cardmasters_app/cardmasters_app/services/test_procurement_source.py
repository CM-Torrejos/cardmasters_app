from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

import frappe

from . import batch_handler
from .procurement_source import ProcurementSources, validate_order_increases, validate_request_items


def line(name="row", **values):
	row = frappe._dict(name=name, idx=1, item_code="NRM", meta=Mock(get_label=str))
	row.set = row.__setitem__
	row.update(values)
	return row


def document(doctype, name, *items, **values):
	fields = dict(
		doctype=doctype, name=name, docstatus=1, company="C", items=list(items),
		check_permission=Mock(), status="", is_return=False,
	)
	return SimpleNamespace(**(fields | values))


class TestProcurementSources(TestCase):
	def setUp(self):
		self.so = document("Sales Order", "SO", line("a"), line("b"))
		self.mr = document("Material Request", "MR", line("m"), material_request_type="Purchase")
		self.po = document("Purchase Order", "PO", line("x", sales_order="SO", sales_order_item="a"),
			line("y", sales_order="SO", sales_order_item="b"))
		self.docs = {(d.doctype, d.name): d for d in [self.so, self.mr, self.po]}
		self.enterContext(patch("frappe.get_doc", side_effect=lambda dt, name: self.docs[dt, name]))
		self.enterContext(patch("frappe.get_cached_value", side_effect=lambda dt, code, field: code == "NRM"))
		self.enterContext(patch("frappe.throw", side_effect=frappe.ValidationError))
		self.sources = ProcurementSources("C")

	def test_repeated_codes_need_exact_lines(self):
		for row in [line(), line(sales_order="SO"), line(sales_order_item="a"),
				line(sales_order="SO", sales_order_item="foreign")]:
			with self.assertRaises(frappe.ValidationError):
				self.sources.resolve(row, retail=True)
		row = line(sales_order="SO", sales_order_item="b")
		self.assertEqual(self.sources.resolve(row, retail=True).name, "b")
		self.so.check_permission.assert_called_once_with("read")

	def test_single_match_and_explicit_mr_link(self):
		self.so.items.pop()
		row = line(sales_order="SO")
		self.sources.resolve(row, retail=True)
		self.assertEqual(row.sales_order_item, "a")
		self.mr.items[0].update(sales_order="SO", sales_order_item="a")
		row = line(material_request="MR")
		self.assertEqual(self.sources.resolve(row, retail=True).name, "a")
		self.assertEqual((row.material_request_item, row.sales_order, row.sales_order_item), ("m", "SO", "a"))

	def test_independent_mr_does_not_accept_unrelated_so(self):
		self.assertEqual(self.sources.resolve(line(material_request="MR"), retail=True).name, "m")
		with self.assertRaises(frappe.ValidationError):
			self.sources.resolve(line(material_request="MR", sales_order="SO", sales_order_item="b"), retail=True)

	def test_reject_invalid_source(self):
		for field, value in [("company", "Other"), ("docstatus", 0), ("docstatus", 2), ("status", "Closed")]:
			with self.subTest(field=field, value=value), patch.object(self.so, field, value):
				with self.assertRaises(frappe.ValidationError):
					ProcurementSources("C").resolve(line(sales_order="SO", sales_order_item="a"), retail=True)
		self.so.check_permission.side_effect = frappe.PermissionError
		with self.assertRaises(frappe.PermissionError):
			self.sources.resolve(line(sales_order="SO", sales_order_item="a"), retail=True)

	def test_supporting_materials(self):
		self.mr.material_request_type = "Manufacture"
		self.mr.items[0].item_code = "BAG"
		validate_request_items(self.mr)
		row = line(item_code="CANVAS", material_request="MR", sales_order="SO")
		self.sources.resolve(row, retail=False)
		self.assertIsNone(row.material_request_item)
		self.assertIsNone(row.sales_order_item)
		row.material_request_item = "m"
		with self.assertRaises(frappe.ValidationError):
			self.sources.resolve(row, retail=False)
		self.mr.items[0].item_code = "NRM"
		with self.assertRaises(frappe.ValidationError):
			validate_request_items(self.mr)
		with self.assertRaises(frappe.ValidationError):
			self.sources.resolve(line(material_request="MR"), retail=True)

	def test_closed_so_existing_commitment_only(self):
		self.so.status = "Closed"
		receipt = document("Purchase Receipt", "PR")
		row = line(purchase_order="PO", purchase_order_item="x")
		self.assertEqual(self.sources.receipt(receipt, row, retail=True).name, "a")
		self.po.items[0].stock_qty = 2
		after = document("Purchase Order", "PO", line("x", sales_order="SO", sales_order_item="a", stock_qty=1))
		validate_order_increases(self.po, after)
		after.items[0].stock_qty = 3
		with self.assertRaises(frappe.ValidationError):
			validate_order_increases(self.po, after)

	def test_po_cannot_be_reassigned_on_receipt(self):
		for row in [line(purchase_order="PO"), line(purchase_order_item="x"),
				line(purchase_order="PO", purchase_order_item="x", sales_order_item="b"),
				line(purchase_order="PO", purchase_order_item="y", item_code="OTHER")]:
			with self.assertRaises(frappe.ValidationError):
				self.sources.receipt(frappe._dict(), row, retail=True)

	def test_repeated_item_maps_by_purchase_order_line(self):
		rows = [line(purchase_order="PO", purchase_order_item=key) for key in ("y", "x", "y")]
		doc = document("Purchase Receipt", "PR", *rows)
		with patch.object(batch_handler, "procurement_batch", side_effect=lambda source, create: source.name):
			batch_handler.assign_procurement_batches(doc)
		self.assertEqual([row.batch_no for row in rows], ["b", "a", "b"])
		self.assertTrue(all(row.use_serial_batch_fields and row.sales_order == "SO" for row in rows))

	def test_return_uses_original_receipt_even_after_closure(self):
		self.docs["Purchase Receipt", "PR"] = document("Purchase Receipt", "PR",
			line("r", sales_order="SO", sales_order_item="b", batch_no="original"))
		self.so.status = "Closed"
		row = line(purchase_receipt_item="r")
		doc = document("Purchase Receipt", "return", row, is_return=1, return_against="PR")
		batch_handler.assign_procurement_batches(doc)
		self.assertEqual((row.batch_no, row.sales_order_item), ("original", "b"))
		row.batch_no = "other"
		with self.assertRaises(frappe.ValidationError):
			batch_handler.assign_procurement_batches(doc)

	def test_purchase_request_requires_explicit_sale_line(self):
		validate_request_items(self.mr)
		self.mr.items[0].sales_order = "SO"
		with self.assertRaises(frappe.ValidationError):
			validate_request_items(self.mr)
		self.mr.items[0].sales_order_item = "b"
		validate_request_items(self.mr)
		self.so.status = "Closed"
		with self.assertRaises(frappe.ValidationError):
			validate_request_items(self.mr)

	def test_delivery_needs_exact_so_row(self):
		for key in (None, "other"):
			with self.assertRaises(frappe.ValidationError):
				self.sources.delivery(line(against_sales_order="SO", so_detail=key))
		self.assertEqual(self.sources.delivery(line(against_sales_order="SO", so_detail="a")).name, "a")

	def test_return_cannot_select_another_receipt_line(self):
		self.docs["Purchase Receipt", "PR"] = document("Purchase Receipt", "PR", line("r"))
		doc = document("Purchase Receipt", "return", is_return=1, return_against="PR")
		with self.assertRaises(frappe.ValidationError):
			self.sources.receipt(doc, line(purchase_receipt_item="foreign"), retail=True)
