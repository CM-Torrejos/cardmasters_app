from unittest import TestCase
from unittest.mock import Mock, patch

import frappe

from cardmasters_app.cardmasters_app.services import outstanding_balance as balances


class TestSalesOrderAmounts(TestCase):
    def setUp(self):
        self.order = Mock(status="To Bill", grand_total=1000, advance_paid=0)
        self.order.name = "SO-1"
        self.order.is_new.return_value = False

    def test_commercial_amount_sources(self):
        for sponsored, expected in ((None, 1000), (400, 600), (1000, 0)):
            memo = frappe._dict(sponsored_amount=sponsored, commercial_amount=123) if sponsored is not None else None
            with self.subTest(sponsored=sponsored), patch.object(
                frappe.db, "get_value", return_value=memo
            ), patch.object(frappe, "get_all", return_value=[]):
                balances.set_sales_order_amounts(self.order)
                self.assertEqual(self.order.custom_commercial_amount, expected)
                self.assertEqual(self.order.custom_outstanding_balance, expected)

    def test_repriced_order_refreshes_memo_and_balance(self):
        memo = frappe._dict(name="CM-1", sponsored_amount=2000, commercial_amount=8000)
        for new_total, expected in ((12000, 10000), (9000, 7000)):
            self.order.grand_total = new_total
            with self.subTest(new_total=new_total), patch.object(
                frappe.db, "get_value", return_value=memo
            ), patch.object(frappe, "get_all", return_value=[]), patch.object(
                frappe.db, "get_values", return_value=[memo]
            ), patch.object(frappe.db, "set_value") as write:
                balances.set_sales_order_amounts(self.order)
                balances.sync_linked_memo_amounts(self.order)
                self.assertEqual(self.order.custom_commercial_amount, expected)
                self.assertEqual(self.order.custom_outstanding_balance, expected)
                write.assert_called_once_with(
                    "Credit Memo", "CM-1", {"commercial_amount": expected}, update_modified=False
                )

    def test_order_saves_reject_negative_but_allow_fully_sponsored(self):
        self.order.currency = "PHP"
        memo = frappe._dict(sponsored_amount=1000)
        with patch.object(frappe.db, "get_value", return_value=memo), patch.object(
            frappe, "get_all", return_value=[]
        ), patch.object(balances, "fmt_money", side_effect=lambda value, currency: str(value)):
            for event in ("validate", "before_update_after_submit"):
                self.order.grand_total = 999
                with self.subTest(event=event), self.assertRaisesRegex(frappe.ValidationError, "negative"):
                    balances.set_sales_order_amounts(self.order, event)
                self.order.grand_total = 1000
                balances.set_sales_order_amounts(self.order, event)
                self.assertEqual(self.order.custom_commercial_amount, 0)

    def test_legacy_sponsorship_survives_repeated_updates(self):
        memo = frappe._dict(amount=150, commercial_amount=0, sponsored_amount=0)
        memo.update(balances.memo_amounts(1000, memo))
        self.assertEqual(memo.sponsored_amount, 150)
        self.assertEqual(balances.memo_amounts(1200, memo)["commercial_amount"], 1050)

    def test_invoice_above_commercial_amount_with_partially_applied_advance(self):
        self.order.custom_commercial_amount = 600
        self.order.advance_paid = 150
        invoice = frappe._dict(grand_total=1000, outstanding_amount=750)
        with patch.object(frappe, "get_all", side_effect=[["SI-1"], [invoice], [100]]):
            self.assertEqual(balances.calculate_outstanding(self.order), 300)

    def test_closed_order_keeps_commercial_amount(self):
        self.order.status = "Closed"
        with patch.object(frappe.db, "get_value", return_value=frappe._dict(sponsored_amount=400)):
            balances.set_sales_order_amounts(self.order)
        self.assertEqual(self.order.custom_commercial_amount, 600)
        self.assertEqual(self.order.custom_outstanding_balance, 0)
