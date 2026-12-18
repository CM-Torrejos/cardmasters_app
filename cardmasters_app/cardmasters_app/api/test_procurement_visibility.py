from unittest import TestCase
from unittest.mock import patch

import frappe

from . import subcontracting
from .material_request import get_procurement_progress
from .sales_order import get_sales_order_procurement_progress


class TestProcurementVisibility(TestCase):
    @patch("frappe.get_doc")
    @patch("frappe.has_permission", return_value=False)
    def test_restricted_source_returns_no_data(self, permission, get_doc):
        self.assertIsNone(get_sales_order_procurement_progress("SO"))
        self.assertIsNone(get_procurement_progress("MR"))
        self.assertIsNone(subcontracting.get_procurement("Work Order", "WO"))
        for call in permission.call_args_list:
            self.assertFalse(call.kwargs.get("throw"))

    @patch.object(subcontracting, "_attach_activity")
    @patch.object(subcontracting, "_attach_ordered_items")
    @patch("frappe.get_doc", return_value=frappe._dict(name="WO"))
    def test_supplier_requires_its_own_read_permission(self, *_):
        for allowed in (False, True):
            po = frappe._dict(name="PO", supplier="Vendor", custom_work_order="WO")

            def can_read(dt, *args, **kwargs):
                return dt != "Supplier" or not kwargs.get("doc") or allowed

            with self.subTest(allowed=allowed), patch("frappe.has_permission", side_effect=can_read), \
                    patch("frappe.get_list", return_value=["Vendor"]), \
                    patch.object(subcontracting, "_visible", side_effect=[[], [po], [], []]):
                result = subcontracting.get_procurement("Work Order", "WO")
                self.assertEqual(result[0].name, "PO")
                self.assertEqual("Vendor" in frappe.as_json(result), allowed)
