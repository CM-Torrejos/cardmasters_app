# Copyright (c) 2026, Shan Torrejos and contributors
# For license information, please see license.txt

from collections import defaultdict

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import flt

from cardmasters_app.cardmasters_app.services.outstanding_balance import (
	memo_amounts, refresh_sales_order_amounts, validate_sponsorship_total,
)


class CreditMemo(Document):
	def validate(self):
		if not self.sales_order:
			return

		order = frappe.get_doc("Sales Order", self.sales_order, for_update=True)
		self.validate_unique_sales_order()
		if self.sponsored_items_table:
			self.set_sponsored_item_amounts(order)
		elif self.get_doc_before_save() and self.get_doc_before_save().sponsored_items_table:
			self.sponsored_amount = 0

		amounts = memo_amounts(order.grand_total, self)
		if self.docstatus == 1:
			validate_sponsorship_total(order.grand_total, amounts, order.currency)
		self.update(amounts)

	def set_sponsored_item_amounts(self, order):
		items_by_name = {item.name: item for item in order.items}
		items_by_code = defaultdict(list)
		for item in order.items:
			items_by_code[item.item_code].append(item)

		sponsored_qty = defaultdict(float)
		for row in self.sponsored_items_table:
			item = items_by_name.get(row.sales_order_item)
			if not row.sales_order_item and len(items_by_code[row.item_code]) == 1:
				item = items_by_code[row.item_code][0]
			if not item or item.item_code != row.item_code:
				frappe.throw(_("Credit Memo row {0} has no matching Sales Order item. "
					"Remove the row or recreate the draft from the current Sales Order.").format(row.idx))

			qty, rate = flt(row.sponsored_quantity), flt(row.sponsored_rate)
			if qty < 0 or rate < 0:
				frappe.throw(_("Credit Memo row {0}: sponsored quantity and rate must be zero or greater.").format(row.idx))
			sponsored_qty[item.name] += qty
			if flt(sponsored_qty[item.name], item.precision("qty")) > flt(item.qty, item.precision("qty")):
				frappe.throw(_("Credit Memo row {0}: the total sponsored quantity exceeds the current "
					"Sales Order quantity of {1}. Review the sponsored quantities before trying again.").format(row.idx, item.qty))
			if flt(row.rate, row.precision("rate")) != flt(item.rate, row.precision("rate")):
				frappe.throw(_("The Sales Order rate for Credit Memo row {0} has changed. "
					"Reload the draft and review its sponsored rate before trying again.").format(row.idx))

			row.sales_order_item = item.name
			row.quantity, row.rate, row.amount = item.qty, item.rate, item.amount
			row.sponsored_amount = flt(qty * rate, row.precision("sponsored_amount"))

		self.sponsored_amount = sum(row.sponsored_amount for row in self.sponsored_items_table)

	def validate_unique_sales_order(self):
		if not self.sales_order:
			return
			
		# Look for existing Credit Memos with the same Sales Order
		existing_cm = frappe.db.exists(
			"Credit Memo", 
			{
				"sales_order": self.sales_order,
				"name": ("!=", self.name), # Exclude the current document being saved
				"docstatus": ("<", 2)      # Ignore Cancelled documents
			}
		)
		
		if existing_cm:
			frappe.throw(f"An active Credit Memo (<b>{existing_cm}</b>) already exists for Sales Order <b>{self.sales_order}</b>.")

	def on_submit(self):
		refresh_sales_order_amounts(self.sales_order)

	def on_cancel(self):
		refresh_sales_order_amounts(self.sales_order)
