from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

import frappe

from . import procurement_items as purchasing


class TestPurchaseSelection(TestCase):
	def setUp(self):
		self.rows = [
			frappe._dict(name=name, idx=i, item_code="NRM", custom_particulars=name,
				uom="Box", conversion_factor=5, supplier="Supplier")
			for i, name in enumerate(("Tea", "Coffee"), 1)
		]
		self.so = SimpleNamespace(doctype="Sales Order", name="SO", items=self.rows, company="C",
			status="Open", docstatus=1, check_permission=Mock(), packed_items=[])
		self.enterContext(patch.object(frappe, "get_doc", return_value=self.so))
		self.enterContext(patch.object(frappe, "has_permission", return_value=True))
		self.enterContext(patch.object(frappe, "throw", side_effect=frappe.ValidationError))
		self.enterContext(patch.object(purchasing, "suggestions", return_value={"Tea": 0, "Coffee": 75}))

	def test_covered_sibling_and_conversion(self):
		lines = purchasing.get_candidates("C", "Sales Order", "SO", "NRM")
		self.assertEqual([(r["sales_order_item"], r["qty"]) for r in lines], [("Tea", 0), ("Coffee", 15)])
		self.so.check_permission.assert_called_once_with("read")
		self.assertEqual(purchasing.get_candidates("C", "Sales Order", "SO", "RM"), [])

	def test_closed_upstream_order_does_not_hide_standalone_request_line(self):
		self.rows[0].sales_order = "SO"
		self.so.status = "Closed"
		request = SimpleNamespace(doctype="Material Request", name="MR", items=self.rows, company="C",
			material_request_type="Purchase", status="Pending", docstatus=1, check_permission=Mock())
		with patch.object(frappe, "get_doc", side_effect=[request, self.so]):
			lines = purchasing.get_candidates("C", "Material Request", "MR", "NRM")
		self.assertEqual([line["name"] for line in lines], ["Coffee"])
		self.so.check_permission.assert_called_once_with("read")

	def test_closed_or_unrelated_source(self):
		self.so.status = "Closed"
		with self.assertRaises(frappe.ValidationError):
			purchasing.get_candidates("C", "Sales Order", "SO")
		with self.assertRaises(frappe.ValidationError):
			purchasing.get_candidates("C", "Employee", "SO")

	def test_selection_scoped_to_native_mapping(self):
		from erpnext.selling.doctype.sales_order import sales_order

		for row in self.rows:
			row.as_dict = Mock(return_value={"item_code": row.item_code, "supplier": row.supplier})
		old = frappe.flags.selected_children

		def mapper(*args):
			self.assertEqual(frappe.flags.selected_children["items"], ["Coffee"])
			raise RuntimeError("mapper failed")

		for default, method in enumerate(("make_purchase_order", "make_purchase_order_for_default_supplier")):
			with patch.object(sales_order, method, side_effect=mapper), self.assertRaises(RuntimeError):
				purchasing.make_selected_order("SO", ["Coffee"], default)
			self.assertIs(frappe.flags.selected_children, old)
		with self.assertRaises(frappe.ValidationError):
			purchasing.make_selected_order("SO", ["missing"])
