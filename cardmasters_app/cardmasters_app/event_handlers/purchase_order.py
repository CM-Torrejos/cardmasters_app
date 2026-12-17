import frappe
from frappe import _


def _subcontracting_settings():
	settings = frappe.get_cached_doc("Cardmasters Settings")
	return {
		"service_items": [row.item_code for row in settings.subcontracted_service_items],
		"finished_good": settings.subcontracted_finished_good_item,
	}


@frappe.whitelist()
def get_subcontracting_settings():
	frappe.has_permission("Purchase Order", "create", throw=True)
	return _subcontracting_settings()


def _work_order_source(wo):
	# Older Work Orders can have only the native source link.
	fields = {"Sales Order": "sales_order", "Material Request": "material_request"}
	field = fields.get(wo.custom_document)
	if field:
		name = wo.custom_document_id or wo.get(field)
	elif not wo.custom_document and bool(wo.sales_order) != bool(wo.material_request):
		field = "sales_order" if wo.sales_order else "material_request"
		name = wo.get(field)
	else:
		return {}
	return {field: name} if name else {}


@frappe.whitelist()
def get_work_order_source(work_order):
	wo = frappe.get_doc("Work Order", work_order)
	wo.check_permission("read")
	return _work_order_source(wo)


def apply_work_order_source(doc, method=None):
	previous = doc.get_doc_before_save()
	work_order = doc.custom_work_order if doc.is_subcontracted else None
	old_work_order = previous.custom_work_order if previous and previous.is_subcontracted else None
	old_source = {}
	if old_work_order and old_work_order != work_order:
		old_source = _work_order_source(frappe.get_cached_doc("Work Order", old_work_order))
	source = _work_order_source(frappe.get_cached_doc("Work Order", work_order)) if work_order else {}
	for row in doc.items:
		for field, name in old_source.items():
			if row.get(field) == name and not row.get(field + "_item"):
				row.set(field, None)
		for field, name in source.items():
			if not row.get(field) and not row.get(field + "_item"):
				row.set(field, name)


def apply_subcontracting_settings(doc, method=None):
	if not doc.is_new() or not doc.is_subcontracted or doc.is_old_subcontracting_flow:
		return

	settings = _subcontracting_settings()
	if not settings["service_items"] or not settings["finished_good"]:
		frappe.throw(_("Set Subcontracted Service Items and Subcontracted Finished Good Item in Cardmasters Settings."))

	allowed_items = set(settings["service_items"])
	for row in doc.items:
		if row.item_code not in allowed_items:
			frappe.throw(_("Row {0}: {1} is not listed under Subcontracted Service Items in Cardmasters Settings.").format(
				row.idx, frappe.bold(row.item_code)
			))
		row.fg_item = settings["finished_good"]


@frappe.whitelist()
def get_procurement_service_rows(sales_order, purchase_order, selected_rows=None):
	from cardmasters_app.cardmasters_app.services.procurement_items import procurement_service_rows

	return procurement_service_rows(sales_order, purchase_order, "Purchase Order", selected_rows)
