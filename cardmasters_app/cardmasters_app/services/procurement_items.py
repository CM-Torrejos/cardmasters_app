from copy import copy

import frappe
from frappe import _

from .procurement_balance import suggestions
from .procurement_source import ProcurementSources


def procurement_service_rows(sales_order, document, doctype):
	values = frappe.parse_json(document)
	if values.get("doctype") != doctype or values.get("docstatus") != 0 or values.get("is_return"):
		frappe.throw(_("Select a draft {0}.").format(_(doctype)))

	target = frappe.get_doc(values)
	if values.get("__islocal"):
		frappe.has_permission(doctype, "create", throw=True)
	else:
		frappe.get_doc(doctype, target.name).check_permission("write")

	source = ProcurementSources(target.company).document("Sales Order", sales_order)
	linked = {row.sales_order_item for row in target.items}
	target.set("items", [])
	quantities = suggestions(source)
	for row in source.items:
		if row.name in linked or not quantities.get(row.name):
			continue
		item = target.append("items", {
			"item_code": row.item_code,
			"description": row.description,
			"custom_particulars": row.custom_particulars,
			"sales_order": source.name,
			"sales_order_item": row.name,
			"qty": quantities[row.name] / (row.conversion_factor or 1),
			"uom": row.uom,
			"stock_uom": row.stock_uom,
			"conversion_factor": row.conversion_factor,
			"schedule_date": row.delivery_date,
			"project": source.project,
			"warehouse": target.set_warehouse or row.warehouse,
		})

		if doctype == "Purchase Receipt":
			item.received_qty = item.qty

	target.set_missing_item_details()
	return [
		{field.fieldname: row.get(field.fieldname) for field in row.meta.fields
		 if row.get(field.fieldname) is not None}
		for row in target.items
	]


def apply_order_suggestions(doc, method, source, table_maps):
	"""Use ERPNext's supplier filters, selected rows and calculations with retail coverage."""
	if source.doctype not in ("Sales Order", "Material Request"):
		return
	if source.doctype == "Material Request" and source.material_request_type != "Purchase":
		return
	mapping = table_maps.get(source.doctype + " Item")
	if not mapping or mapping.get("doctype") != "Purchase Order Item":
		return
	quantities = suggestions(source)
	if not quantities:
		return

	def for_mapping(row):
		if row.name not in quantities:
			return row
		# The native mapper tests ordered_qty and, for an MR, falls back to received_qty.
		# Only the callbacks see these values. Never modify the source document.
		view = copy(row)
		view.ordered_qty = row.stock_qty - quantities[row.name]
		view.received_qty = 0
		return view

	condition = mapping.get("condition")
	update = mapping.get("postprocess")
	if condition:
		mapping["condition"] = lambda row: condition(for_mapping(row))
	if update:
		mapping["postprocess"] = lambda row, target, parent: update(for_mapping(row), target, parent)
