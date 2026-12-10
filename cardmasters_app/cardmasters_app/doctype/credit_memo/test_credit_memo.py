from unittest import TestCase
from unittest.mock import Mock

import frappe

from cardmasters_app.cardmasters_app.doctype.credit_memo.credit_memo import CreditMemo


class TestDraftSponsorship(TestCase):
	def setUp(self):
		self.item = frappe._dict(name="SO-ITEM-1", item_code="CARD", qty=5, rate=30, amount=150)
		self.item.precision = lambda field: 2
		self.order = Mock(items=[self.item])
		self.row = frappe._dict(
			idx=1, sales_order_item=self.item.name, item_code="CARD", quantity=10, rate=30,
			sponsored_quantity=2, sponsored_rate=15, sponsored_amount=9999,
		)
		self.row.precision = self.item.precision
		self.memo = Mock(sponsored_items_table=[self.row])

	def test_recomputes_amount_from_entered_sponsorship_and_current_order(self):
		CreditMemo.set_sponsored_item_amounts(self.memo, self.order)
		self.assertEqual((self.row.quantity, self.row.rate, self.row.amount), (5, 30, 150))
		self.assertEqual(self.row.sponsored_amount, 30)
		self.assertEqual(self.memo.sponsored_amount, 30)

	def test_split_rows_cannot_exceed_current_quantity(self):
		self.memo.sponsored_items_table.append(frappe._dict(self.row, idx=2, sponsored_quantity=4))
		with self.assertRaisesRegex(frappe.ValidationError, "current Sales Order quantity"):
			CreditMemo.set_sponsored_item_amounts(self.memo, self.order)

	def test_changed_rate_requires_review(self):
		self.item.rate = 25
		with self.assertRaisesRegex(frappe.ValidationError, "rate.*changed"):
			CreditMemo.set_sponsored_item_amounts(self.memo, self.order)

	def test_replaced_row_cannot_match_by_item_code(self):
		self.item.name = "REPLACEMENT"
		with self.assertRaisesRegex(frappe.ValidationError, "no matching Sales Order item"):
			CreditMemo.set_sponsored_item_amounts(self.memo, self.order)
