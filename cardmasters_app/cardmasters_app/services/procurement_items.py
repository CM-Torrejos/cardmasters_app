import frappe
from frappe import _

from .procurement_source import ProcurementSources, is_retail


def procurement_service_rows(sales_order, document, doctype):
	from frappe.utils import flt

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
	received = {}
	if doctype == "Purchase Receipt":
		for entry in frappe.get_all(
			"Purchase Receipt Item",
			filters={"sales_order": source.name, "docstatus": 1, "parentfield": "items"},
			fields=["sales_order_item", "sum(stock_qty) as stock_qty"],
			group_by="sales_order_item",
		):
			received[entry.sales_order_item] = entry.stock_qty

	for row in source.items:
		used_qty = received.get(row.name) if doctype == "Purchase Receipt" else row.ordered_qty
		if row.name in linked or row.stock_qty <= flt(used_qty):
			continue
		if not is_retail(row.item_code):
			continue
		item = target.append("items", {
			"item_code": row.item_code,
			"description": row.description,
			"custom_particulars": row.custom_particulars,
			"sales_order": source.name,
			"sales_order_item": row.name,
			"qty": (row.stock_qty - flt(used_qty)) / (row.conversion_factor or 1),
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
