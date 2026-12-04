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
def get_procurement_service_rows(sales_order, purchase_order):
	from cardmasters_app.cardmasters_app.services.procurement_items import procurement_service_rows

	return procurement_service_rows(sales_order, purchase_order, "Purchase Order")
