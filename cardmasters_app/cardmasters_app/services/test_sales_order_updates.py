from copy import deepcopy
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

import frappe

from cardmasters_app.cardmasters_app.services import sales_order_updates as api
from cardmasters_app.cardmasters_app.services.production_balance import Balance


class TestSalesOrderUpdates(TestCase):
    def setUp(self):
        self.user = "rep@example.test"
        self.row = frappe._dict(name="LINE", idx=1, item_code="CARD", qty=50, stock_qty=50,
                                rate=5, uom="Nos", conversion_factor=1, delivery_date="2026-12-20",
                                custom_particulars="Blue", custom_delivery_time="9:00:00")
        self.order = SimpleNamespace(name="SO", items=[self.row], modified="v1", customer="A", docstatus=1,
                                     get=lambda k: "A" if k == "customer" else None,
                                     has_permission=lambda key: True)
        self.doc = frappe._dict(name="REQ", requested_by=self.user, modified="v2", sales_order="SO",
                                original=frappe.as_json(api.snapshot(self.order)), proposal=frappe.as_json(api.snapshot(self.order)))
        self.rights = frappe._dict(approve=False, request=True, enabled=True)
        self.fake = self.enterContext(patch.object(api, "frappe", wraps=frappe))
        self.fake.session = frappe._dict(user=self.user)
        self.fake.throw.side_effect = lambda message, exc=frappe.ValidationError: self.raise_error(exc, message)
        self.fake.parse_json.side_effect = frappe.parse_json
        self.fake._dict = frappe._dict
        self.fake.as_json.side_effect = frappe.as_json
        self.fake.get_doc.return_value = self.order
        self.enterContext(patch.object(api, "get_order", return_value=self.order))
        self.pending = self.enterContext(patch.object(api, "pending", return_value=self.doc))
        self.balance = Balance(50, allocation=40, manufactured=30)
        self.enterContext(patch.object(api, "load_balances", return_value={"LINE": self.balance}))
        self.finish = self.enterContext(patch.object(api, "finish"))
        self.apply = self.enterContext(patch.object(api, "apply"))
        self.proposal = api.snapshot(self.order)
        self.proposal["rows"][0]["custom_particulars"] = "Red"

    @staticmethod
    def raise_error(exc, message):
        raise exc(message)

    def test_permissions_precedence_and_read_only_requester(self):
        self.fake.get_cached_doc.return_value = frappe._dict(enable_sales_order_update_requests=1,
            sales_order_request_roles=[frappe._dict(role="Rep")], sales_order_approval_roles=[frappe._dict(role="Head")])
        self.fake.get_roles.return_value = ["Rep", "Head"]
        self.assertTrue(api.access(self.order).approve)
        self.assertFalse(api.access(self.order).request)
        self.order.has_permission = lambda k: False
        self.assertFalse(api.access(self.order).approve)
        self.fake.get_roles.return_value = ["Rep"]
        self.assertTrue(api.access(self.order).request)
        self.fake.get_cached_doc.return_value.enable_sales_order_update_requests = 0
        self.assertFalse(api.access(self.order).request)

    def test_ownership_and_duplicate(self):
        with patch.object(api, "access", return_value=self.rights):
            with self.assertRaises(frappe.ValidationError):
                api.submit_request("SO", "v1", self.proposal)
            self.fake.session.user = "other"
            with self.assertRaises(frappe.PermissionError):
                api.submit_request("SO", "v1", self.proposal, request_name="REQ", version="v2")
            for action in ("Approve", "Reject", "Withdraw"):
                with self.assertRaises(frappe.PermissionError):
                    api.resolve("SO", "REQ", "v2", action)
            self.fake.session.user = self.user
            api.resolve("SO", "REQ", "v2", "Withdraw")
            self.finish.assert_called_once_with(self.doc, "Withdrawn")
            self.apply.assert_not_called()

    def test_stale_request_or_original_cannot_be_approved(self):
        self.fake.session.user = "head"
        self.rights.approve = True
        with patch.object(api, "access", return_value=self.rights):
            for name, version, modified in (("OTHER", "v2", "v1"), ("REQ", "old", "v1"), ("REQ", "v2", "old")):
                with self.assertRaises(frappe.ValidationError):
                    api.resolve("SO", name, version, "Approve", modified=modified, proposal=self.proposal)
            self.row.custom_particulars = "Green"
            with self.assertRaises(frappe.ValidationError):
                api.resolve("SO", "REQ", "v2", "Approve", modified="v1", proposal=self.proposal)
            self.finish.assert_not_called()
            self.apply.assert_not_called()

    def test_production_advances_while_waiting(self):
        self.fake.session.user = "head"
        self.rights.approve = True
        self.proposal["rows"][0]["qty"] = 45
        api.validate(self.order, self.proposal)
        self.balance.manufactured = 47
        with patch.object(api, "access", return_value=self.rights), self.assertRaises(frappe.ValidationError):
            api.resolve("SO", "REQ", "v2", "Approve", modified="v1", proposal=self.proposal)
        self.finish.assert_not_called()
        self.apply.assert_not_called()

    def test_unchanged_overage_and_locked_customer(self):
        self.balance.manufactured = 70
        clean = api.validate(self.order, self.proposal)
        self.assertEqual(clean["rows"][0]["custom_particulars"], "Red")
        self.assertEqual(self.row.custom_particulars, "Blue")
        self.proposal["customer"] = "Other"
        with self.assertRaises(frappe.ValidationError):
            api.validate(self.order, self.proposal)

    def test_row_identity_removal_and_duplicate_items(self):
        self.assertEqual(api.changes(api.snapshot(self.order), self.proposal), {"LINE": ["custom_particulars"]})
        self.assertEqual(api.changes(api.snapshot(self.order), {"rows": []}), {"LINE": ["removed"]})
        with self.assertRaises(frappe.ValidationError):
            api.validate(self.order, api.snapshot(self.order))
        self.proposal["rows"].append(deepcopy(self.proposal["rows"][0]))
        with self.assertRaises(frappe.ValidationError):
            api.validate(self.order, self.proposal)
        self.proposal["rows"][1]["docname"] = "other-order"
        with self.assertRaises(frappe.ValidationError):
            api.validate(self.order, self.proposal)

    def test_form_edits_use_standard_permissions_outside_protected_fields(self):
        edited = deepcopy(self.order)
        edited.get_doc_before_save = lambda: self.order
        edited.flags = frappe._dict()
        edited.delivery_date = edited.items[0].delivery_date = "2026-12-23"
        edited.custom_delivery_time = edited.items[0].custom_delivery_time = "14:30:00"
        edited.po_no = "PO-123"
        edited.items[0].warehouse = "Main"
        with patch.object(api, "access", return_value=self.rights) as access:
            api.guard_form_edit(edited)
            access.assert_not_called()

        # A direct reschedule must not let an older proposal overwrite the date.
        with self.assertRaises(frappe.ValidationError):
            api.ensure_fresh(edited, "v1", self.doc)

    def test_form_schedule_change_cannot_mask_protected_edits(self):
        edited = deepcopy(self.order)
        edited.get_doc_before_save = lambda: self.order
        edited.flags = frappe._dict()
        edited.items[0].delivery_date = "2026-12-23"
        with patch.object(api, "access", return_value=self.rights):
            for field, value in (("qty", 51), ("rate", 6), ("custom_particulars", "Red"),
                                 ("item_code", "OTHER"), ("uom", "Box"), ("conversion_factor", 2)):
                with self.subTest(field=field), patch.dict(edited.items[0], {field: value}):
                    with self.assertRaises(frappe.PermissionError):
                        api.guard_form_edit(edited)
            for field in api.HEADER:
                edited.get = lambda k: "Other" if k == field else self.order.get(k)
                with self.subTest(field=field), self.assertRaises(frappe.PermissionError):
                    api.guard_form_edit(edited)

    def test_direct_updates_and_self_approval(self):
        with patch.object(api, "access", return_value=self.rights):
            with self.assertRaises(frappe.PermissionError):
                api.check_direct("SO")
            self.rights.approve = True
            with self.assertRaises(frappe.PermissionError):
                api.resolve("SO", "REQ", "v2", "Approve", modified="v1", proposal=self.proposal)
            with self.assertRaises(frappe.ValidationError):
                api.check_direct("SO")
            self.pending.return_value = None
            self.assertIs(api.check_direct("SO"), self.order)
