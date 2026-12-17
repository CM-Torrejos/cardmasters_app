from copy import copy

import frappe
from frappe import _
from frappe.utils import cint

from .procurement_balance import suggestions
from .procurement_source import INACTIVE_STATUSES, ProcurementSources, check_document


def _candidates(source, item_code=None):
	"""Include covered lines so an outstanding sibling can never be inferred by accident."""
	quantities = suggestions(source)
	is_request = source.doctype == "Material Request"
	for row in source.items:
		if item_code and row.item_code != item_code:
			continue
		if row.name not in quantities:
			if not (is_request and item_code):
				continue
			# An ordinary Purchase MR still requires an exact request row.
			stock_qty = max(0, row.stock_qty - (row.ordered_qty or 0))
		else:
			stock_qty = quantities[row.name]
		yield {
			"name": row.name, "idx": row.idx, "item_code": row.item_code,
			"custom_particulars": row.custom_particulars, "stock_qty": stock_qty,
			"qty": stock_qty / (row.conversion_factor or 1), "uom": row.uom,
			"sales_order": row.sales_order if is_request else source.name,
			"sales_order_item": row.sales_order_item if is_request else row.name,
		}


@frappe.whitelist()
def get_candidates(company, source_type, source_name, item_code=None):
	if source_type not in ("Sales Order", "Material Request"):
		frappe.throw(_("Select a Sales Order or Material Request."))
	sources = ProcurementSources(company)
	source = sources.document(source_type, source_name)
	if source_type == "Sales Order":
		return list(_candidates(source, item_code))
	if source.material_request_type != "Purchase":
		frappe.throw(_("Select a Purchase request for this item."))
	# A mixed request may still have open lines after one customer order closes.
	lines = []
	for line in _candidates(source, item_code):
		if line["sales_order"]:
			order = sources.document("Sales Order", line["sales_order"], existing=True)
			if order.status in INACTIVE_STATUSES:
				continue
		lines.append(line)
	return lines


@frappe.whitelist(methods=["POST"])
def make_selected_order(source_name, selected_rows, default_supplier=0):
	"""Retain ERPNext's supplier and bundle handling, narrowing its code filter by row ID."""
	from erpnext.selling.doctype.sales_order.sales_order import (
		make_purchase_order, make_purchase_order_for_default_supplier,
	)

	frappe.has_permission("Purchase Order", "create", throw=True)
	source = frappe.get_doc("Sales Order", source_name)
	check_document(source, source.company)
	names = set(frappe.parse_json(selected_rows) or [])
	selected = [row for row in source.items if row.name in names]
	if not names or len(selected) != len(names):
		frappe.throw(_("Select current Sales Order rows."))
	default_supplier = cint(default_supplier)
	if default_supplier and any(not row.supplier for row in selected):
		frappe.throw(_("Select rows with a default supplier."))
	previous = frappe.flags.selected_children
	frappe.flags.selected_children = {
		"items": list(names),
		"packed_items": [row.name for row in source.packed_items if row.parent_detail_docname in names],
	}
	try:
		make = make_purchase_order_for_default_supplier if default_supplier else make_purchase_order
		return make(source.name, [row.as_dict() for row in selected])
	finally:
		frappe.flags.selected_children = previous


def procurement_service_rows(sales_order, document, doctype, selected_rows=None):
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
	selected = set(frappe.parse_json(selected_rows)) if selected_rows not in (None, "") else None
	by_name = {row.name: row for row in source.items}
	covered = []
	for candidate in _candidates(source):
		row = by_name[candidate["name"]]
		if row.name in linked or (selected is not None and row.name not in selected):
			continue
		if not candidate["qty"] and selected is None:
			continue
		item = target.append("items", {
			"item_code": row.item_code,
			"description": row.description,
			"custom_particulars": row.custom_particulars,
			"sales_order": source.name,
			"sales_order_item": row.name,
			"qty": candidate["qty"],
			"uom": row.uom,
			"stock_uom": row.stock_uom,
			"conversion_factor": row.conversion_factor,
			"schedule_date": row.delivery_date,
			"project": source.project,
			"warehouse": target.set_warehouse or row.warehouse,
		})

		if not candidate["qty"]:
			covered.append(item)
		if doctype == "Purchase Receipt":
			item.received_qty = item.qty

	if not target.items:
		return []
	target.set_missing_item_details()
	for item in covered:
		item.qty = item.stock_qty = item.received_qty = None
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
