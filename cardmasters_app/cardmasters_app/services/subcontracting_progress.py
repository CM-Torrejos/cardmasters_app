import frappe
from frappe import _


def work_order_dashboard(data):
	data.setdefault("non_standard_fieldnames", {}).update({
		"Purchase Order": "custom_work_order",
		"Subcontracting Order": "custom_work_order",
	})
	data.setdefault("transactions", []).append({
		"label": _("Subcontracting"), "items": ["Purchase Order", "Subcontracting Order"],
	})
	return data


def validate_source_work_order(doc, method=None):
	if doc.doctype == "Purchase Order":
		if not doc.is_subcontracted:
			doc.custom_work_order = None
			return
	elif doc.purchase_order:
		source = frappe.db.get_value("Purchase Order", doc.purchase_order, "custom_work_order")
		if source:
			if doc.custom_work_order and doc.custom_work_order != source:
				frappe.throw(_("The Work Order must match the subcontracted Purchase Order."))
			doc.custom_work_order = source

	if doc.custom_work_order:
		wo = frappe.db.get_value("Work Order", doc.custom_work_order, ["company", "docstatus"], as_dict=True)
		if not wo or wo.docstatus == 2 or wo.company != doc.company:
			frappe.throw(_("Select a non-cancelled Work Order in the same company."))


def affected_work_orders(doc):
	if doc.doctype == "Subcontracting Order":
		previous = doc.get_doc_before_save()
		return sorted({name for name in (doc.custom_work_order, previous and previous.custom_work_order) if name})

	orders = {row.subcontracting_order for row in doc.items if row.subcontracting_order}
	if not orders:
		return []
	return sorted(set(filter(None, frappe.get_all(
		"Subcontracting Order", filters={"name": ["in", list(orders)]}, pluck="custom_work_order"
	))))


def lock_work_orders(doc, method=None):
	# Concurrent receipts for different orders can finish the same Work Order.
	for name in affected_work_orders(doc):
		frappe.db.get_value("Work Order", name, "name", for_update=True)


def apply_received_progress(doc, method=None):
	if doc.docstatus == 2 or doc.is_new():
		return False

	pending = [
		row for row in doc.operations
		if row.custom_progress != "Done" and row.operation
		and frappe.get_cached_value("Operation", row.operation, "is_subcontracting_operation")
	]
	if not pending:
		return False

	# Check each line independently: an excess on one line cannot cover a shortfall on another.
	# Returns carry negative accepted qty. Draft orders must still be received.
	lines = frappe.db.sql("""
		SELECT sco.docstatus, item.qty, COALESCE(SUM(received.qty), 0) AS accepted_qty
		FROM `tabSubcontracting Order` sco
		LEFT JOIN `tabSubcontracting Order Item` item ON item.parent = sco.name
		LEFT JOIN `tabSubcontracting Receipt Item` received
			ON received.subcontracting_order_item = item.name AND received.subcontracting_order = sco.name
			AND received.docstatus = 1 AND COALESCE(received.is_scrap_item, 0) = 0
		WHERE sco.custom_work_order = %s AND sco.docstatus < 2
		GROUP BY sco.name, sco.docstatus, item.name, item.qty
		FOR UPDATE
	""", doc.name, as_dict=True)
	if not lines or any(r.docstatus != 1 or not r.qty or r.accepted_qty < r.qty for r in lines):
		return False
	for row in pending:
		row.custom_progress = "Done"
	return True


def refresh_linked_progress(doc, method=None):
	for name in affected_work_orders(doc):
		wo = frappe.get_doc("Work Order", name, for_update=True)
		if apply_received_progress(wo):
			wo.save(ignore_permissions=True)
