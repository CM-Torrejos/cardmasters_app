from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

import frappe

from . import delegation_progress as progress
from ..event_handlers.work_order import complete_operations_on_workflow_transition


class TestDelegationProgress(TestCase):
	def test_each_line_requires_its_own_stock_quantity(self):
		lines = [frappe._dict(name="a", stock_qty=20), frappe._dict(name="b", stock_qty=10)]
		self.assertEqual(progress.delegation_status([], {}), "Not Started")
		for arrivals, expected in [
			({}, "In Progress"),
			({"a": 30}, "In Progress"),
			({"a": 21, "b": 9}, "In Progress"),
			({"a": 20, "b": 10}, "Done"),
		]:
			with self.subTest(arrivals=arrivals):
				self.assertEqual(progress.delegation_status(lines, arrivals), expected)

	def test_only_manufacture_with_requesting_work_order_is_delegation(self):
		for kind, parent, expected in [
			("Manufacture", "WO", True), ("Manufacture", None, False),
			("Purchase", "WO", False), ("Material Transfer", "WO", False),
		]:
			request = frappe._dict(material_request_type=kind, work_order=parent)
			self.assertEqual(progress.is_delegated_request(request), expected)

	@patch("frappe.get_cached_doc")
	def test_immediate_parent_and_exact_batch_source(self, load):
		load.return_value = SimpleNamespace(name="MR", material_request_type="Manufacture", work_order="parent",
			company="C", docstatus=1, status="Submitted", custom_for_branch="Makati", custom_production_branch="Davao",
			items=[frappe._dict(name="detail", item_code="FG")])
		child = frappe._dict(company="C", material_request="MR", production_item="FG",
			custom_for_branch="Cebu", custom_production_type="Make to Stock")
		with self.assertRaises(frappe.ValidationError):
			progress.inherit_request(child)
		child.material_request_item = "detail"
		progress.inherit_request(child)
		self.assertEqual((child.custom_for_branch, child.custom_production_branch), ("Makati", "Davao"))
		self.assertEqual((child.custom_document_id, child.custom_document_item_id), ("MR", "detail"))
		self.assertEqual(child.custom_production_type, "Make to Order (Internal)")

	@patch("frappe.db.get_single_value", side_effect=[1, "Pending Consumption"])
	@patch("frappe.get_cached_value", side_effect=lambda dt, op, field: field == "is_delegation_operation" and op == "Delegate")
	@patch.object(progress, "received_quantities", return_value={"a": 60})
	@patch("frappe.db.sql", return_value=[frappe._dict(name="a", stock_qty=100)])
	def test_handoff_and_manual_edits(self, sql, receipts, operation, settings):
		row = frappe._dict(operation="Delegate", custom_progress="Done")
		other = frappe._dict(operation="Print", custom_progress="Not Started", is_delegation_operation=1)
		doc = frappe._dict(name="WO", docstatus=1, operations=[row, other], workflow_state="Pending Consumption",
			is_new=Mock(return_value=False), get_doc_before_save=Mock(return_value={"workflow_state": "In Production"}))
		self.assertTrue(progress.apply_progress(doc))
		self.assertFalse(progress.apply_progress(doc))
		complete_operations_on_workflow_transition(doc)
		self.assertEqual((row.custom_progress, other.custom_progress), ("In Progress", "Done"))
		self.assertEqual((row.is_delegation_operation, other.is_delegation_operation), (1, 0))

	@patch.object(progress, "dispatch_requests")
	def test_transit_receipt_requires_original_batch_and_route(self, lookup):
		lookup.return_value = {"d": frappe._dict(work_order="WO", transit="T", destination="Cebu", item_code="FG", batch="MR_a")}
		row = frappe._dict(ste_detail="d", against_stock_entry="send", s_warehouse="T", t_warehouse="Cebu",
			item_code="FG", batch_no="MR_a")
		doc = SimpleNamespace(purpose="Material Transfer", outgoing_stock_entry="send", items=[row])
		for field in ("batch_no", "t_warehouse", "s_warehouse", "against_stock_entry", "item_code"):
			with self.subTest(field=field), patch.dict(row, {field: "wrong"}), self.assertRaises(frappe.ValidationError):
				progress.validate_transfer(doc)

	@patch.object(progress, "refresh")
	@patch.object(progress, "dispatch_requests")
	def test_unlinked_repeat_trip_and_local_movements_are_ignored(self, lookup, refresh):
		lookup.return_value = {}
		progress.transfer_changed(frappe._dict(purpose="Material Transfer", outgoing_stock_entry="repeat"))
		progress.transfer_changed(frappe._dict(purpose="Material Transfer"))
		refresh.assert_not_called()
		lookup.return_value = {i: frappe._dict(work_order="parent") for i in (1, 2)}
		progress.transfer_changed(frappe._dict(purpose="Material Transfer", outgoing_stock_entry="original"))
		refresh.assert_called_once_with("parent")
