import frappe
from frappe import _


def validate_item_batches(doc, method=None):
	for row in doc.items:
		if not row.custom_batch_no:
			continue
		if not frappe.get_cached_value("Item", row.item_code, "has_batch_no"):
			frappe.throw(_("Row {0}: Batch No can only be set for a batch-tracked item.").format(row.idx))
		if frappe.get_cached_value("Batch", row.custom_batch_no, "item") != row.item_code:
			frappe.throw(_("Row {0}: Batch {1} does not belong to item {2}.").format(
				row.idx, frappe.bold(row.custom_batch_no), frappe.bold(row.item_code)
			))


def unlink_batch_from_order_items(doc, method=None):
	filters = {"custom_batch_no": doc.name}
	parents = frappe.get_all("Subcontracting Order Item", filters=filters, pluck="parent")
	if parents:
		frappe.db.set_value("Subcontracting Order Item", filters, "custom_batch_no", None, update_modified=False)
		for parent in set(parents):
			frappe.clear_document_cache("Subcontracting Order", parent)
	if method == "before_cancel":
		doc.custom_subcontracting_order = None


def unlink_order_from_batches(doc, method=None):
	frappe.db.set_value("Batch", {"custom_subcontracting_order": doc.name},
		"custom_subcontracting_order", None, update_modified=False)
