from collections import defaultdict

import frappe
from frappe import _
from frappe.utils import flt
from erpnext.subcontracting.doctype.subcontracting_receipt.subcontracting_receipt import SubcontractingReceipt


def return_inputs(original, items):
	"""Prorate each accepted line's actual consumption. Rejections consumed no accepted units."""
	sources = {row.name: row for row in original.items}
	consumed = defaultdict(list)
	for material in original.supplied_items:
		if material.consumed_qty:
			consumed[material.reference_name].append(material)

	for row in items:
		if row.is_scrap_item:
			continue
		source = sources.get(row.subcontracting_receipt_item)
		if not source or source.item_code != row.item_code or (
			source.subcontracting_order_item != row.subcontracting_order_item
			or source.subcontracting_order != row.subcontracting_order
		):
			frappe.throw(_("Row {0} must match the original subcontract receipt line.").format(row.idx))
		if not source.qty or (source.rejected_qty and row.warehouse == source.rejected_warehouse):
			continue
		for material in consumed[source.name]:
			yield row, material, material.consumed_qty * row.qty / source.qty


class CustomSubcontractingReceipt(SubcontractingReceipt):
	def create_raw_materials_supplied(self, raw_material_table="supplied_items"):
		"""ERPNext v15 rebuilds return inputs from the BOM even under transfer backflush."""
		super().create_raw_materials_supplied(raw_material_table)
		if not self.is_return or self.backflush_based_on != "Material Transferred for Subcontract":
			return

		if not self.return_against:
			frappe.throw(_("Select the original submitted Subcontracting Receipt."))
		original = frappe.get_doc("Subcontracting Receipt", self.return_against)
		if original.docstatus != 1 or original.is_return or original.company != self.company:
			frappe.throw(_("Select the original submitted Subcontracting Receipt."))

		# Keep the return's own batch/serial controls. Never copy an outward bundle
		# from the original receipt or post a generic BOM input that was never used.
		generated = defaultdict(list)
		for material in self.supplied_items:
			generated[material.reference_name, material.rm_item_code].append(material)
		for row in self.items:
			row.rm_cost_per_qty = row.rm_supp_cost = 0
		self.set(raw_material_table, [])
		for row, material, qty in return_inputs(original, self.items):
			matches = generated[row.name, material.rm_item_code]
			if matches:
				target = self.append(raw_material_table, matches.pop(0))
			else:
				target = self.append(raw_material_table, {key: material.get(key) for key in (
					"rm_item_code", "main_item_code", "stock_uom", "item_name", "description",
					"conversion_factor", "expense_account", "cost_center", "subcontracting_order",
					"use_serial_batch_fields",
				)})
				target.reference_name = row.name
			target.idx = len(self.supplied_items)
			target.consumed_qty = target.required_qty = flt(qty, target.precision("consumed_qty"))
