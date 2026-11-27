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
