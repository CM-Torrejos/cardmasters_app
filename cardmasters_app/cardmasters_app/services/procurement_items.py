import frappe
from frappe import _

from cardmasters_app.cardmasters_app.services.batch_handler import procurement_batch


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

	source = frappe.get_doc("Sales Order", sales_order)
	source.check_permission("read")
	if source.docstatus != 1 or source.company != target.company:
		frappe.throw(_("Select a submitted Sales Order from the same company."))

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
		if not frappe.get_cached_value("Item", row.item_code, "custom_procurement_service_item"):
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
			item.batch_no = procurement_batch(source.name, row.name, row.item_code, create=True)
			item.use_serial_batch_fields = 1

	target.set_missing_item_details()
	return [
		{field.fieldname: row.get(field.fieldname) for field in row.meta.fields
		 if row.get(field.fieldname) is not None}
		for row in target.items
	]
