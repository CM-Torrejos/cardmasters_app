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
        for memo_amount, expected in ((None, 1000), (600, 600), (0, 0)):
            with self.subTest(memo_amount=memo_amount), patch.object(
                frappe.db, "get_value", return_value=memo_amount
            ), patch.object(frappe, "get_all", return_value=[]):
                balances.set_sales_order_amounts(self.order)
                self.assertEqual(self.order.custom_commercial_amount, expected)
                self.assertEqual(self.order.custom_outstanding_balance, expected)

    def test_invoice_above_commercial_amount_with_partially_applied_advance(self):
        self.order.custom_commercial_amount = 600
        self.order.advance_paid = 150
        invoice = frappe._dict(grand_total=1000, outstanding_amount=750)
        with patch.object(frappe, "get_all", side_effect=[["SI-1"], [invoice], [100]]):
            self.assertEqual(balances.calculate_outstanding(self.order), 300)

    def test_closed_order_keeps_commercial_amount(self):
        self.order.status = "Closed"
        with patch.object(frappe.db, "get_value", return_value=600):
            balances.set_sales_order_amounts(self.order)
        self.assertEqual(self.order.custom_commercial_amount, 600)
        self.assertEqual(self.order.custom_outstanding_balance, 0)
