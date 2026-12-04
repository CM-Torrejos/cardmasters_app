import frappe
from frappe.model.mapper import get_mapped_doc
from frappe.utils import flt

from cardmasters_app.cardmasters_app.services.batch_handler import procurement_batch, resolve_sales_order_batch


@frappe.whitelist()
def make_purchase_receipt_from_sales_order(source_name, target_doc=None, args=None):
	return _map_receipt(source_name, target_doc, args)


@frappe.whitelist()
def make_procurement_receipt(source_name):
	return _map_receipt(source_name, procurement_only=True)


def _map_receipt(source_name, target_doc=None, args=None, procurement_only=False):
	if isinstance(args, str):
		args = frappe.parse_json(args)

	filtered_children = set((args or {}).get("filtered_children") or [])

	def set_missing_values(source, target):
		if procurement_only and not target.items:
			frappe.throw(frappe._("No Procurement Service Items were selected from this order."))
		target.run_method("set_missing_values")
		target.run_method("calculate_taxes_and_totals")

	def update_item(source, target, source_parent):
		target.qty = flt(source.qty) if procurement_only else flt(source.qty) - flt(source.delivered_qty)
		target.stock_qty = flt(target.qty) * flt(source.conversion_factor or 1)
		target.sales_order = source_parent.name
		target.sales_order_item = source.name

		if frappe.get_cached_value("Item", source.item_code, "custom_procurement_service_item"):
			target.batch_no = procurement_batch(source_parent.name, source.name, source.item_code, create=True)
			target.use_serial_batch_fields = 1
		elif source.item_code and frappe.get_cached_value("Item", source.item_code, "has_batch_no"):
			item_specifics = (source.get("custom_item_specifics") or "").strip() or None
			found_batch = resolve_sales_order_batch(
				so_name=source_parent.name,
				so_detail=source.name,
				item_code=source.item_code,
				item_specifics=item_specifics,
			)
			if found_batch:
				target.batch_no = found_batch
				target.use_serial_batch_fields = 1

	def item_condition(doc):
		if filtered_children and doc.name not in filtered_children:
			return False
		if procurement_only:
			return frappe.get_cached_value("Item", doc.item_code, "custom_procurement_service_item")
		return flt(doc.qty) > flt(doc.delivered_qty)

	return get_mapped_doc(
		"Sales Order",
		source_name,
		{
			"Sales Order": {
				"doctype": "Purchase Receipt",
				"validation": {
					"docstatus": ["=", 1],
				},
				"field_no_map": [
					"naming_series",
					"taxes_and_charges",
					"tc_name",
					"terms",
					"currency",
					"conversion_rate",
					"price_list_currency",
					"plc_conversion_rate",
					"set_warehouse",
					"contact_person",
					"contact_display",
					"contact_email",
					"contact_mobile",
					"shipping_address",
					"shipping_address_display",
					"additional_discount_percentage",
					"discount_amount",
					"base_discount_amount",
				],
			},
			"Sales Order Item": {
				"doctype": "Purchase Receipt Item",
				"field_map": {
					"name": "sales_order_item",
					"parent": "sales_order",
					"uom": "uom",
					"stock_uom": "stock_uom",
					"conversion_factor": "conversion_factor",
				},
				"field_no_map": [
					"rate",
					"base_rate",
					"amount",
					"base_amount",
					"net_rate",
					"net_amount",
					"pricing_rules",
				],
				"postprocess": update_item,
				"condition": item_condition,
			},
		},
		target_doc,
		set_missing_values,
	)


@frappe.whitelist(methods=["POST"])
def get_procurement_service_rows(sales_order, purchase_receipt):
	from cardmasters_app.cardmasters_app.services.procurement_items import procurement_service_rows

	return procurement_service_rows(sales_order, purchase_receipt, "Purchase Receipt")


def warn_matching_purchase_orders(doc, method=None):
	from html import escape

	from frappe.utils import get_url_to_form

	if doc.is_return or not frappe.has_permission("Purchase Order", "read"):
		return
	rows = [
		row for row in doc.items
		if row.item_code and not (row.purchase_order or row.purchase_order_item)
	]
	if not rows:
		return

	def link(doctype, name):
		return f'<a href="{escape(get_url_to_form(doctype, name))}">{escape(name)}</a>'

	# Each reference matches independently on mixed receipts.
	keys = {}
	matches = {}
	for field in ("sales_order", "material_request"):
		field_keys = {}
		for row in rows:
			reference = row.get(field)
			if not reference:
				continue
			detail = None
			if field == "sales_order" and frappe.get_cached_value("Item", row.item_code, "custom_procurement_service_item"):
				detail = row.sales_order_item
				if not detail:
					continue
			key = (row.item_code, reference, detail)
			field_keys[key] = set()
			keys[(row.idx, field)] = key
		if not field_keys:
			continue
		references = sorted({key[1] for key in field_keys})
		for line in frappe.get_all(
			"Purchase Order Item",
			filters={"parenttype": "Purchase Order", "parentfield": "items", "docstatus": ["<", 2],
			         "item_code": ["in", sorted({key[0] for key in field_keys})], field: ["in", references]},
			fields=["parent", "item_code", "sales_order_item", field],
		):
			for detail in ((None, line.sales_order_item) if field == "sales_order" else (None,)):
				key = (line.item_code, line.get(field), detail)
				if key in field_keys:
					field_keys[key].add(line.parent)
		matches.update({(field, key): names for key, names in field_keys.items()})

	names = set().union(*matches.values())
	if not names:
		return
	orders = {
		order.name: order.status for order in frappe.get_list(
			"Purchase Order",
			filters={"name": ["in", list(names)], "company": doc.company, "docstatus": ["<", 2]},
			fields=["name", "status"], limit_page_length=0,
		)
	}
	table_rows = []
	for (idx, field), key in keys.items():
		item_code, reference, _detail = key
		doctype = "Sales Order" if field == "sales_order" else "Material Request"
		order_links = [
			f'<div>{link("Purchase Order", name)} <small class="text-muted">{escape(frappe._(orders[name]))}</small></div>'
			for name in sorted(matches[(field, key)].intersection(orders))
		]
		if order_links:
			row_label = frappe._("Row {0}").format(idx)
			table_rows.append(
				f'<tr><td>{link("Item", item_code)}'
				f'<div class="small text-muted">{row_label} · {link(doctype, reference)}</div></td>'
				f'<td>{"".join(order_links)}</td></tr>'
			)
	if table_rows:
		message = frappe._("If these items are for an existing Purchase Order, create the receipt from that order.")
		frappe.msgprint(
			f'<p>{message}</p><div class="table-responsive"><table class="table table-sm">'
			f'<thead><tr><th scope="col">{frappe._("Receipt item")}</th>'
			f'<th scope="col">{frappe._("Matching Purchase Order")}</th></tr></thead>'
			f'<tbody>{"".join(table_rows)}</tbody></table></div>',
			title=frappe._("Matching Purchase Orders found"), indicator="orange",
		)
