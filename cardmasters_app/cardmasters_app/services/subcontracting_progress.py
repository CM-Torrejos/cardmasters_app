from collections import defaultdict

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
	else:
		source = frappe.db.get_value("Purchase Order", {
			"name": doc.purchase_order, "is_subcontracted": 1, "docstatus": 1, "company": doc.company,
		}, "custom_work_order")
		if not source:
			frappe.throw(_("Select a submitted subcontracted Purchase Order with a Work Order."))
		if doc.custom_work_order and doc.custom_work_order != source:
			frappe.throw(_("The Work Order must match the subcontracted Purchase Order."))
		doc.custom_work_order = source

	if not doc.custom_work_order:
		frappe.throw(_("Select the Work Order for this subcontract."))
	_check_work_order(doc, doc.custom_work_order)


def _check_work_order(doc, name, *, lock=False):
	wo = frappe.db.get_value("Work Order", name, ["company", "docstatus"], as_dict=True, for_update=lock)
	if doc.docstatus != 2 and (not wo or wo.company != doc.company or wo.docstatus == 2):
		frappe.throw(_("Select a non-cancelled Work Order in the same company."))


def affected_work_orders(doc):
	if doc.doctype in ("Purchase Order", "Subcontracting Order"):
		if not doc.docstatus or not doc.custom_work_order:
			return []
		return [doc.custom_work_order]

	orders = {row.subcontracting_order for row in doc.items if not row.is_scrap_item}
	if not orders:
		return []
	filters = {"name": ["in", list(orders)]}
	if doc.docstatus == 1:
		filters.update(company=doc.company, docstatus=1)
	links = frappe.get_all("Subcontracting Order", filters=filters, fields=["name", "custom_work_order"])
	if doc.docstatus == 1 and (len(links) != len(orders) or any(not row.custom_work_order for row in links)):
		frappe.throw(_("Each subcontracted item must reference an order with a Work Order."))
	return sorted({row.custom_work_order for row in links if row.custom_work_order})


def lock_work_orders(doc, method=None):
	# Concurrent receipts for different orders can finish the same Work Order.
	for name in affected_work_orders(doc):
		_check_work_order(doc, name, lock=True)


def is_outsourcing(row):
	return bool(row.operation and frappe.get_cached_value("Operation", row.operation, "is_subcontracting_operation"))


def outsourcing_status(commitments, lines):
	"""An SCO replaces its share of the PO, but each output line needs its own receipts."""
	allocated = defaultdict(int)
	complete = False
	for line in lines:
		allocated[line.purchase_order_item] += line.qty
		if line.status == "Closed":
			continue
		if not line.qty or line.accepted_qty < line.qty:
			return "In Progress"
		complete = True

	for row in commitments:
		if not row.fg_item_qty or allocated[row.name] < row.fg_item_qty:
			return "In Progress"
	return "Done" if complete else "Not Started"


def received_progress(name):
	# Compare FG units, not service quantities or the quantity of the originating WO.
	# Closing a PO releases only its unallocated remainder. Submitted SCOs stand on their own.
	commitments = frappe.db.sql("""
		SELECT item.name, item.fg_item_qty
		FROM `tabPurchase Order` po
		JOIN `tabPurchase Order Item` item ON item.parent = po.name AND item.parentfield = 'items'
		WHERE po.custom_work_order = %s AND po.is_subcontracted = 1
			AND po.is_old_subcontracting_flow = 0 AND po.docstatus = 1 AND po.status != 'Closed'
		FOR UPDATE
	""", name, as_dict=True)
	# ERPNext v15 does not persist return_qty_from_rejected_warehouse on these rows.
	# Its rejected return uses the original rejection warehouse as the source.
	lines = frappe.db.sql("""
		SELECT sco.status, item.purchase_order_item, item.qty,
			COALESCE(SUM(CASE WHEN received.qty < 0 AND original.rejected_qty > 0
				AND received.warehouse = original.rejected_warehouse THEN 0 ELSE received.qty END), 0) AS accepted_qty
		FROM `tabSubcontracting Order` sco
		JOIN `tabSubcontracting Order Item` item ON item.parent = sco.name AND item.parentfield = 'items'
		LEFT JOIN `tabSubcontracting Receipt Item` received
			ON received.subcontracting_order_item = item.name AND received.subcontracting_order = sco.name
			AND received.docstatus = 1 AND COALESCE(received.is_scrap_item, 0) = 0
		LEFT JOIN `tabSubcontracting Receipt Item` original ON original.name = received.subcontracting_receipt_item
		WHERE sco.custom_work_order = %s AND sco.docstatus = 1
		GROUP BY sco.status, item.name, item.purchase_order_item, item.qty
		FOR UPDATE
	""", name, as_dict=True)
	return outsourcing_status(commitments, lines)


def apply_received_progress(doc, method=None):
	if doc.docstatus == 2:
		return False

	managed = []
	for row in doc.operations:
		row.is_subcontracting_operation = int(is_outsourcing(row))
		if row.is_subcontracting_operation:
			managed.append(row)
	if not managed:
		return False

	status = "Not Started" if doc.is_new() else received_progress(doc.name)
	changed = False
	for row in managed:
		if row.custom_progress != status:
			row.custom_progress = status
			changed = True
	return changed


def refresh_linked_progress(doc, method=None):
	for name in affected_work_orders(doc):
		wo = frappe.get_doc("Work Order", name, for_update=True)
		if apply_received_progress(wo):
			wo.save(ignore_permissions=True)
