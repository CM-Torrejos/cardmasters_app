"""Interbranch production follows the immediate requesting WO and the dispatch MR row."""

import frappe
from frappe import _
from frappe.utils import flt


def is_delegation(row):
	return bool(row.operation and frappe.get_cached_value("Operation", row.operation, "is_delegation_operation"))


def validate_operation(doc, method=None):
	if doc.is_subcontracting_operation and doc.is_delegation_operation:
		frappe.throw(_("Choose either subcontracting or delegation for this operation."))


def is_delegated_request(doc):
	return doc.material_request_type == "Manufacture" and bool(doc.work_order)


def validate_request(doc, method=None):
	if not is_delegated_request(doc):
		return
	parent = frappe.db.get_value("Work Order", doc.work_order,
		["company", "docstatus", "custom_production_branch"], as_dict=True)
	if not parent or parent.docstatus == 2 or parent.company != doc.company:
		frappe.throw(_("Choose a valid requesting Work Order in this company."))
	doc.custom_for_branch = parent.custom_production_branch
	if not doc.custom_for_branch or not doc.custom_production_branch or doc.custom_for_branch == doc.custom_production_branch:
		frappe.throw(_("Delegation requires a requesting branch and a different Production Branch."))
	destination = frappe.get_cached_value("Branch", doc.custom_for_branch, "custom_source_warehouse")
	sources = dispatch_warehouses(doc.custom_production_branch)
	if not destination or not sources or destination in sources:
		frappe.throw(_("Configure distinct requesting and producing branch warehouses before delegating."))
	code = frappe.db.get_single_value("Cardmasters Settings", "delegated_finished_good_item")
	if not code or any(row.item_code != code for row in doc.items):
		frappe.throw(_("Use the Delegated Finished Good Item configured in Cardmasters Settings for every delegated row."))
	item = frappe.get_cached_doc("Item", code)
	if not item.is_stock_item or not item.has_batch_no or item.custom_procurement_service_item or (
		code == frappe.db.get_single_value("Cardmasters Settings", "subcontracted_finished_good_item")
	):
		frappe.throw(_("Configure a dedicated batched stock item for delegation."))
	if not frappe.db.exists("BOM", dict(item=code, company=doc.company, is_active=1, is_default=1, docstatus=1)):
		frappe.throw(_("Set a submitted, active default BOM for {0}.").format(code))


def dispatch_warehouses(branch):
	return set(filter(None, frappe.get_cached_value("Branch", branch,
		["custom_source_warehouse", "custom_target_warehouse"]) or []))


def inherit_request(doc, method=None):
	if not doc.material_request:
		return
	request = frappe.get_cached_doc("Material Request", doc.material_request)
	if not is_delegated_request(request):
		return
	if request.docstatus != 1 or request.status == "Stopped" or request.company != doc.company or not any(
		row.name == doc.material_request_item and row.item_code == doc.production_item for row in request.items
	):
		frappe.throw(_("Choose the matching row of an active delegated Material Request."))
	doc.custom_for_branch = request.custom_for_branch
	doc.custom_production_branch = request.custom_production_branch
	doc.custom_production_type = "Make to Order (Internal)"
	doc.custom_document = "Material Request"
	doc.custom_document_id = request.name
	doc.custom_document_item_id = doc.material_request_item


def delegation_status(lines, received):
	if not lines:
		return "Not Started"
	for line in lines:
		if line.stock_qty <= 0 or flt(received.get(line.name, 0) - line.stock_qty, 6) < 0:
			return "In Progress"
	return "Done"


def received_quantities(name):
	# Only the original dispatch declares fulfillment. Ordinary repeat trips carry no
	# MR link. Both submitted rows must have posted the exact MR batch via transit.
	rows = frappe.db.sql("""
		SELECT i.name, SUM(ABS(b.qty)) AS qty
		FROM `tabMaterial Request` mr
		JOIN `tabMaterial Request Item` i ON i.parent = mr.name
		JOIN `tabBranch` src ON src.name = mr.custom_production_branch
		JOIN `tabBranch` dst ON dst.name = mr.custom_for_branch
		JOIN `tabStock Entry Detail` d ON d.material_request = mr.name AND d.material_request_item = i.name
			AND d.item_code = i.item_code AND d.s_warehouse IN (src.custom_source_warehouse, src.custom_target_warehouse)
		JOIN `tabStock Entry` dispatch ON dispatch.name = d.parent AND dispatch.add_to_transit = 1
			AND dispatch.docstatus = 1 AND dispatch.purpose = 'Material Transfer' AND dispatch.company = mr.company
		JOIN `tabWarehouse` transit ON transit.name = d.t_warehouse AND transit.warehouse_type = 'Transit'
		JOIN `tabStock Entry Detail` r ON r.ste_detail = d.name AND r.against_stock_entry = dispatch.name
			AND r.s_warehouse = d.t_warehouse AND r.t_warehouse = dst.custom_source_warehouse AND r.item_code = i.item_code
		JOIN `tabStock Entry` arrival ON arrival.name = r.parent AND arrival.outgoing_stock_entry = dispatch.name
			AND arrival.docstatus = 1 AND arrival.purpose = 'Material Transfer' AND arrival.company = mr.company
		JOIN `tabSerial and Batch Entry` b ON b.parent = r.serial_and_batch_bundle
			AND b.batch_no = CONCAT(mr.name, '_', i.name)
		WHERE mr.work_order = %s AND mr.material_request_type = 'Manufacture'
			AND mr.docstatus = 1 AND mr.status != 'Stopped'
			AND EXISTS (SELECT 1 FROM `tabSerial and Batch Entry` sent
				WHERE sent.parent = d.serial_and_batch_bundle AND sent.batch_no = b.batch_no)
		GROUP BY i.name FOR UPDATE
	""", name)
	return dict(rows)


def apply_progress(doc, method=None):
	if doc.docstatus == 2:
		return False
	managed = []
	for row in doc.operations:
		row.is_delegation_operation = int(is_delegation(row))
		if row.is_delegation_operation:
			managed.append(row)
	if not managed:
		return False
	lines = [] if doc.is_new() else frappe.db.sql("""
		SELECT i.name, i.stock_qty FROM `tabMaterial Request` mr
		JOIN `tabMaterial Request Item` i ON i.parent = mr.name
		WHERE mr.work_order = %s AND mr.material_request_type = 'Manufacture'
			AND mr.docstatus = 1 AND mr.status != 'Stopped' FOR UPDATE
	""", doc.name, as_dict=True)
	status = delegation_status(lines, received_quantities(doc.name) if lines else {})
	changed = False
	for row in managed:
		if row.custom_progress != status:
			row.custom_progress = status
			changed = True
	return changed


def refresh(name):
	wo = frappe.get_doc("Work Order", name, for_update=True)
	if apply_progress(wo):
		wo.save(ignore_permissions=True)


def request_changed(doc, method=None):
	if doc.docstatus and is_delegated_request(doc):
		refresh(doc.work_order)


def dispatch_requests(dispatch):
	if not dispatch:
		return {}
	rows = frappe.db.sql("""
		SELECT d.name, mr.work_order, dst.custom_source_warehouse AS destination,
			d.t_warehouse AS transit, d.item_code, CONCAT(mr.name, '_', d.material_request_item) AS batch
		FROM `tabStock Entry Detail` d
		JOIN `tabMaterial Request` mr ON mr.name = d.material_request
		JOIN `tabBranch` dst ON dst.name = mr.custom_for_branch
		WHERE d.parent = %s AND mr.material_request_type = 'Manufacture'
			AND COALESCE(mr.work_order, '') != ''
	""", dispatch, as_dict=True)
	return {row.name: row for row in rows}


def validate_transfer(doc, method=None):
	if doc.purpose != "Material Transfer":
		return
	if doc.outgoing_stock_entry:
		requests = dispatch_requests(doc.outgoing_stock_entry)
		for row in doc.items:
			request = requests.get(row.ste_detail)
			if not request:
				continue
			if (row.against_stock_entry != doc.outgoing_stock_entry or row.t_warehouse != request.destination
					or row.s_warehouse != request.transit or row.item_code != request.item_code):
				frappe.throw(_("Row {0}: Receive this delegation against the original dispatch into {1}.").format(
					row.idx, request.destination))
			# End Transit drops the MR fields. Check the dispatch batch without
			# copying the MR links onto a second stock movement.
			if row.serial_and_batch_bundle:
				from cardmasters_app.cardmasters_app.api.stock_entry_sources import bundle_quantities

				quantities = bundle_quantities(row.serial_and_batch_bundle)
				if set(quantities) != {request.batch} or flt(quantities[request.batch] - row.transfer_qty, 6):
					frappe.throw(_("Row {0}: Receive only the dispatched batch {1}.").format(row.idx, request.batch))
			elif row.batch_no != request.batch:
				frappe.throw(_("Row {0}: Receive the dispatched batch {1}.").format(row.idx, request.batch))
		for name in sorted({r.work_order for r in requests.values()}):
			frappe.db.get_value("Work Order", name, "name", for_update=True)
		return

	for row in doc.items:
		if not row.material_request:
			continue
		request = frappe.get_cached_doc("Material Request", row.material_request)
		if not is_delegated_request(request):
			continue
		if request.docstatus != 1 or request.status == "Stopped" or request.company != doc.company:
			frappe.throw(_("Row {0}: Select an active delegation in this company.").format(row.idx))
		if not doc.add_to_transit or frappe.get_cached_value("Warehouse", row.t_warehouse, "warehouse_type") != "Transit":
			frappe.throw(_("Row {0}: Send delegated output through a Transit warehouse.").format(row.idx))
		if row.s_warehouse not in dispatch_warehouses(request.custom_production_branch):
			frappe.throw(_("Row {0}: Dispatch delegated output from {1}.").format(row.idx, request.custom_production_branch))


def transfer_changed(doc, method=None):
	if doc.purpose == "Material Transfer" and doc.outgoing_stock_entry:
		for name in sorted({r.work_order for r in dispatch_requests(doc.outgoing_stock_entry).values()}):
			refresh(name)
