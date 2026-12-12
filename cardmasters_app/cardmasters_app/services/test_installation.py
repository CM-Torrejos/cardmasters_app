from unittest import TestCase
from unittest.mock import patch

import frappe

from cardmasters_app.cardmasters_app.services import installation as service


class TestInstallation(TestCase):
    def setUp(self):
        self.settings = frappe._dict(
            enable_installation_smart_prompt=1,
            installation_candidate_items=[frappe._dict(item_code="SIGN")],
        )
        self.order = frappe.new_doc("Sales Order")
        self.sign = self.order.append("items", {"item_code": "SIGN"})
        self.other = self.order.append("items", {"item_code": "PRINT"})
        self.wo = frappe.new_doc("Work Order")
        self.wo.name = "WO-1"
        self.wo.sales_order = "SO-1"
        self.wo.sales_order_item = "ROW-2"

    def validate_order(self):
        with patch.object(frappe, "get_cached_doc", return_value=self.settings):
            service.validate_sales_order(self.order)

    def test_only_unanswered_candidates_block_save(self):
        self.other.custom_installation = service.PENDING
        with self.assertRaises(frappe.ValidationError):
            self.validate_order()
        self.sign.custom_installation = service.NO
        self.validate_order()
        self.assertEqual(self.other.custom_installation, service.PENDING)
        self.assertEqual(self.sign.custom_installation, service.NO)

    def test_prompt_disabled_and_non_candidate_defaults(self):
        self.settings.enable_installation_smart_prompt = 0
        self.validate_order()
        self.assertEqual(self.sign.custom_installation, service.NO)
        self.assertEqual(self.other.custom_installation, service.NO)
        self.settings.enable_installation_smart_prompt = 1
        self.other.custom_installation = ""
        self.validate_order()
        self.assertEqual(self.other.custom_installation, service.NO)

    def test_exact_line_inheritance_and_manual_correction(self):
        with patch.object(frappe.db, "get_value", return_value=service.PENDING) as lookup:
            service.validate_work_order(self.wo)
            lookup.assert_called_once_with(
                "Sales Order Item", {"parent": "SO-1", "name": "ROW-2"}, "custom_installation",
            )
        self.assertEqual(self.wo.custom_installation, service.PENDING)
        self.transition(service.NO, False)
        self.assertEqual(self.wo.custom_installation, service.NO)

    def transition(self, status, manufactured):
        self.wo._doc_before_save = frappe._dict(self.wo.as_dict())
        self.wo.custom_installation = status
        self.wo.custom_has_manufacture_entry = 1
        with patch.object(service, "has_manufacture_entry", return_value=manufactured):
            service.validate_work_order(self.wo)

    def test_cannot_skip_start_or_spoof_readiness(self):
        for status, manufactured in [(service.DONE, True), (service.ONGOING, False)]:
            self.wo.custom_installation = service.PENDING
            with self.assertRaises(frappe.ValidationError):
                self.transition(status, manufactured)

    def test_start_completion_and_audit_fields(self):
        self.wo.custom_installation = service.PENDING
        self.transition(service.ONGOING, True)
        started = self.wo.custom_installation_started_at
        self.assertTrue(started)
        self.assertEqual(self.wo.custom_installation_started_by, frappe.session.user)
        self.wo._doc_before_save = frappe._dict(self.wo.as_dict())
        self.wo.custom_installation_started_at = None
        self.wo.custom_installation = service.DONE
        with patch.object(service, "has_manufacture_entry", return_value=True):
            service.validate_work_order(self.wo)
        self.assertEqual(started, self.wo.custom_installation_started_at)
        self.assertTrue(self.wo.custom_installation_completed_at)
        self.assertEqual(self.wo.custom_installation_completed_by, frappe.session.user)

    def test_partial_entries_and_cancellation(self):
        entry = frappe._dict(purpose="Manufacture", work_order=self.wo.name)
        with patch.object(frappe.db, "set_value") as write, patch.object(
            frappe.db, "exists", side_effect=["SE-1", "SE-2", None],
        ) as exists:
            for event, expected in [("on_submit", 1), ("on_cancel", 1), ("on_cancel", 0)]:
                service.sync_manufacture_entry(entry, event)
                exists.assert_called_with("Stock Entry", {
                    "work_order": "WO-1", "purpose": "Manufacture", "docstatus": 1,
                })
                write.assert_called_with(
                    "Work Order", "WO-1", "custom_has_manufacture_entry", expected, update_modified=False,
                )
            entry.purpose = "Material Transfer for Manufacture"
            service.sync_manufacture_entry(entry, "on_submit")
            self.assertEqual(write.call_count, 3)
