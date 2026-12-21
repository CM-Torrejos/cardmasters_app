from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import MagicMock, patch

import frappe

from cardmasters_app.cardmasters_app.api.production_review import review, sync_particulars
from cardmasters_app.cardmasters_app.services import production_balance as pb


def item(**kwargs):
    return frappe._dict(dict(name="line1", idx=1, parent="SO", stock_qty=100, item_code="PVC", stock_uom="Nos",
                             custom_particulars="Blue"), **kwargs)


def wo(**kwargs):
    return frappe._dict(dict(name="WO", sales_order="SO", sales_order_item="line1", production_item="PVC",
                             stock_uom="Nos", status="In Process", qty=60, docstatus=1,
                             custom_particulars="Blue"), **kwargs)


class TestProductionBalance(TestCase):
    def setUp(self):
        fail = patch.object(pb.frappe, "throw", side_effect=frappe.ValidationError)
        fail.start()
        self.addCleanup(fail.stop)

    def test_archived_output_and_draft(self):
        b = pb.Balance(100)
        b.add(wo(docstatus=0, status="Draft"), 0)
        b.add(wo(name="C", status="Closed"), 10)
        b.add(wo(name="S", status="Stopped"), 5)
        b.add(wo(name="X", docstatus=2), 0)
        b.add(wo(name="B", custom_production_type="Backjob"), 25)
        self.assertEqual((b.allocation, b.manufactured, b.archived_output, b.remaining), (60, 15, 15, 25))

    def test_completed_allocation_does_not_double_count_output(self):
        b = pb.Balance(100)
        b.add(wo(status="Completed"), 60)
        self.assertEqual((b.minimum, b.remaining), (60, 40))
        self.assertFalse(pb.validate_change(item(), b, 60))
        with self.assertRaises(frappe.ValidationError):
            pb.validate_change(item(), b, 59)
        with self.assertRaises(frappe.ValidationError):
            pb.validate_change(item(), b, 0, True)

    def test_existing_deficits_may_improve_or_stay_unchanged(self):
        for planned, made in [(100, 200), (200, 0)]:
            b = pb.Balance(100)
            b.add(wo(qty=planned), made)
            self.assertTrue(pb.validate_change(item(), b, 100))
            self.assertTrue(pb.validate_change(item(), b, 150))
            self.assertFalse(pb.validate_change(item(), b, 200))
            with self.assertRaises(frappe.ValidationError):
                pb.validate_change(item(), b, 99)

    def test_manufacture_floor_and_stopped_output(self):
        b = pb.Balance(100)
        b.add(wo(status="Stopped"), 95)
        with self.assertRaises(frappe.ValidationError):
            pb.validate_change(item(), b, 90)
        self.assertEqual(b.remaining, 5)

    def test_row_identity_and_process_loss(self):
        entries = [frappe._dict(work_order="WO", fg_completed_qty=78, process_loss_qty=v) for v in (0, 74)]
        with patch.object(pb, "frappe", SimpleNamespace(db=MagicMock(), throw=frappe.throw)) as api:
            api.db.sql.side_effect = [[wo(), wo(name="W2", sales_order_item="line2", qty=10)], entries]
            balances = pb.load_balances([item(), item(name="line2")], lock=True)
            self.assertEqual(balances["line1"].manufactured, 82)
            self.assertEqual(balances["line2"].allocation, 10)
            self.assertEqual(balances["line2"].manufactured, 0)
            self.assertIn("docstatus=1", api.db.sql.call_args.args[0])
            self.assertIn("FOR UPDATE", api.db.sql.call_args.args[0])

    def test_incompatible_links_do_not_compare(self):
        for bad in [wo(sales_order="OTHER"), wo(production_item="Other"), wo(stock_uom="Box")]:
            result = review(item(), bad, True)
            self.assertTrue(result.issue)
            self.assertEqual(result.changes, [])
        b = pb.Balance(100, ambiguous=True)
        self.assertFalse(pb.validate_change(item(), b, 100))
        with self.assertRaises(frappe.ValidationError):
            pb.validate_change(item(), b, 80)

    def test_only_outer_space_and_line_endings_ignored(self):
        self.assertFalse(review(item(custom_particulars=" Blue\r\nred "), wo(custom_particulars="Blue\nred")).issue)
        result = review(item(), wo(custom_particulars="blue"), True)
        self.assertEqual([c["sales"] for c in result.changes], ["Blue"])
        self.assertEqual([c["production"] for c in result.changes], ["blue"])

    def test_allocation_edit_does_not_count_current_wo_twice(self):
        b = pb.Balance(100)
        b.add(wo(qty=110), 0)
        b.add(wo(name="other", qty=10), 0)
        with patch.object(pb, "frappe", SimpleNamespace(db=MagicMock(), throw=frappe.throw)) as api, patch.object(pb, "load_balances", return_value={"line1": b}):
            api.db.get_value.return_value = item()
            pb.validate_allocation(wo(qty=110), 105)
            with self.assertRaises(frappe.ValidationError):
                pb.validate_allocation(wo(qty=110), 111)

    def test_final_converted_stock_quantity_is_checked(self):
        before = SimpleNamespace(name="SO", check_permission=lambda perm: None)
        before.items = [item()]
        after = SimpleNamespace()
        after.items = [item(stock_qty=50)]
        with patch.object(pb.frappe, "get_doc", side_effect=[before, after]), \
                patch.object(pb, "load_balances", return_value={"line1": pb.Balance(100, allocation=75)}), \
                patch("erpnext.controllers.accounts_controller.update_child_qty_rate"):
            with self.assertRaises(frappe.ValidationError):
                pb._update_child_qty_rate("Sales Order", '[{"docname":"line1","item_code":"PVC","uom":"Box"}]', "SO")


class TestSyncParticulars(TestCase):
    def setUp(self):
        self.work = wo(modified="now", check_permission=MagicMock(), db_set=MagicMock(), add_comment=MagicMock())
        self.row = item(custom_particulars=" <p>Red</p> ")
        self.order = SimpleNamespace(name="SO", docstatus=1, check_permission=MagicMock(),
                                     items=[item(name="other"), self.row])
        docs = patch.object(frappe, "get_doc", side_effect=[self.work, self.order])
        docs.start()
        self.addCleanup(docs.stop)

    def test_sync_exact_row_and_html(self):
        self.assertTrue(review(self.row, self.work).particulars_conflict)
        self.assertTrue(sync_particulars("WO", "now"))
        self.work.check_permission.assert_called_once_with("write")
        self.order.check_permission.assert_called_once_with("read")
        self.work.db_set.assert_called_once_with("custom_particulars", " <p>Red</p> ", notify=True)
        self.work.add_comment.assert_called_once()

    def test_empty_sales_particulars_clear_work_order(self):
        self.row.custom_particulars = ""
        sync_particulars("WO", "now")
        self.work.db_set.assert_called_once_with("custom_particulars", "", notify=True)

    def test_resolved_conflict_is_noop(self):
        self.row.custom_particulars = " Blue "
        self.assertFalse(sync_particulars("WO", "now"))
        self.work.db_set.assert_not_called()

    def test_bad_link_is_not_a_particulars_conflict(self):
        self.row.parent = "OTHER"
        self.assertFalse(review(self.row, self.work).particulars_conflict)
        with self.assertRaises(frappe.ValidationError):
            sync_particulars("WO", "now")
        self.work.db_set.assert_not_called()

    def test_stale_work_order_is_not_overwritten(self):
        with self.assertRaises(frappe.ValidationError):
            sync_particulars("WO", "old")
        self.work.db_set.assert_not_called()
