# Copyright (c) 2026, Shan Torrejos and contributors
# For license information, please see license.txt

import frappe
from frappe.model.document import Document

from cardmasters_app.cardmasters_app.services.outstanding_balance import memo_amounts, refresh_sales_order_amounts


class CreditMemo(Document):
	def validate(self):
		self.validate_unique_sales_order()
		if self.sales_order:
			grand_total = frappe.db.get_value("Sales Order", self.sales_order, "grand_total", for_update=True)
			if self.sponsored_items_table:
				self.sponsored_amount = sum(row.sponsored_amount or 0 for row in self.sponsored_items_table)
			self.update(memo_amounts(grand_total, self))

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
