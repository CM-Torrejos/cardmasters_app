import frappe
from frappe import _
from frappe.utils import flt
from erpnext.stock.doctype.batch.batch import get_batch_qty
from erpnext.stock.utils import get_valuation_method

from cardmasters_app.cardmasters_app.services.batch_handler import (
	get_batch_source_warehouse,
	resolve_material_request_batch,
)


TRANSFER_PURPOSES = ("Material Transfer", "Material Transfer for Manufacture")
SOURCE_PURPOSES = ("Material Issue", *TRANSFER_PURPOSES)


SOURCE_ROW_FIELDS = {
	"Purchase Receipt": "custom_purchase_receipt_item",
	"Subcontracting Receipt": "custom_subcontracting_receipt_item",
	"Material Request": "material_request_item",
}


def bundle_quantities(bundle):
	quantities = {}
	for entry in frappe.get_all("Serial and Batch Entry", filters={"parent": bundle}, fields=["batch_no", "qty"]):
		if not entry.batch_no:
			frappe.throw(_("Bundle {0} has an entry without a batch.").format(bundle))
		quantities[entry.batch_no] = quantities.get(entry.batch_no, 0) + abs(entry.qty)
	return quantities


def receipt_batches(row):
	if row.serial_and_batch_bundle:
		return bundle_quantities(row.serial_and_batch_bundle)
	if row.batch_no:
		return {row.batch_no: flt(row.qty) * flt(row.conversion_factor or 1)}
	return {}


def request_batch(request, detail, item_code):
	if not detail or not frappe.db.exists("Material Request Item", {"name": detail, "parent": request, "item_code": item_code}):
		frappe.throw(_("Select the matching item row from Material Request {0}.").format(request))
	batch = resolve_material_request_batch(request, detail, item_code)
	if not batch or frappe.db.get_value("Batch", batch, "item") != item_code:
		frappe.throw(_("No matching batch for item {0} on Material Request {1}.").format(item_code, request))
	return batch


def allowed_source_batches(row):
	if not (row.get("custom_subcontracting_receipt") or row.get("custom_subcontracting_receipt_item") or row.get("custom_receipt_batch_no")):
		return {request_batch(row.material_request, row.material_request_item, row.item_code)}

	source = frappe.db.get_value(
		"Subcontracting Receipt Item",
		{"name": row.get("custom_subcontracting_receipt_item"), "parent": row.get("custom_subcontracting_receipt"),
		 "item_code": row.item_code, "docstatus": 1},
		["batch_no", "serial_and_batch_bundle", "qty", "conversion_factor"], as_dict=True,
	)
	if not source or source.qty <= 0:
		frappe.throw(_("Row {0}: Select a submitted subcontracting receipt row with accepted stock.").format(row.idx))
	batches = set(receipt_batches(source))
	receipt_batch = row.get("custom_receipt_batch_no")
	if receipt_batch:
		return batches.intersection({receipt_batch})
	return batches


def enforce_source_batches(doc, method=None):
	"""Pin outgoing rows before ERPNext picks bundles, and recheck them before posting."""
	if doc.purpose == "Material Receipt":
		return
	required = {}
	for row in doc.items:
		mr = row.get("material_request")
		receipt = row.get("custom_subcontracting_receipt")
		if not (mr or receipt or row.get("material_request_item") or row.get("custom_subcontracting_receipt_item")
				or row.get("custom_receipt_batch_no")):
			continue
		if not (row.s_warehouse or doc.from_warehouse or doc.purpose in SOURCE_PURPOSES):
			continue
		if not frappe.get_cached_value("Item", row.item_code, "has_batch_no"):
			continue
		allowed = allowed_source_batches(row)

		if row.serial_and_batch_bundle:
			selected = bundle_quantities(row.serial_and_batch_bundle)
			if not selected or not selected.keys() <= allowed or (row.batch_no and set(selected) != {row.batch_no}):
				frappe.throw(_("Row {0}: The outbound bundle must contain only the source item's batches.").format(row.idx))
			# Prevent the stock controller from expanding a short bundle with other batches.
			if abs(sum(selected.values()) - flt(row.qty) * flt(row.conversion_factor or 1)) > 0.000001:
				frappe.throw(_("Row {0}: The batch bundle quantity must match the stock quantity.").format(row.idx))
		else:
			if method == "on_submit":
				frappe.throw(_("Row {0}: No posted batch bundle for the source item.").format(row.idx))
			if not row.batch_no and len(allowed) == 1:
				row.batch_no = next(iter(allowed))
			if not row.batch_no or row.batch_no not in allowed:
				frappe.throw(_("Row {0}: Select a batch recorded on the source item.").format(row.idx))
			row.use_serial_batch_fields = 1
			selected = {row.batch_no: flt(row.qty) * flt(row.conversion_factor or 1)}

		if method == "before_submit":
			warehouse = row.s_warehouse or doc.from_warehouse
			for batch, qty in selected.items():
				key = (warehouse, row.item_code, batch)
				required[key] = required.get(key, 0) + qty

	validate_batch_stock(doc, required)


def validate_batch_stock(doc, required):
	for (warehouse, item, batch), qty in required.items():
		if not frappe.get_cached_value("Batch", batch, "use_batchwise_valuation") or (
			frappe.db.get_single_value("Stock Settings", "do_not_use_batchwise_valuation")
			and get_valuation_method(item) == "Moving Average"
		):
			frappe.throw(_("Batch-wise valuation is disabled for {0}; this source requires batch-specific costing.").format(batch))
		if not warehouse:
			frappe.throw(_("Select a source warehouse for batch {0}.").format(batch))
		available = get_batch_qty(
			batch_no=batch, warehouse=warehouse, item_code=item,
			posting_date=doc.posting_date, posting_time=doc.posting_time, ignore_voucher_nos=[doc.name],
		)
		if flt(available) + 0.000001 < qty:
			frappe.throw(_("Batch {0} has insufficient stock in {1} for the requested quantity.").format(batch, warehouse))


@frappe.whitelist()
def make_request_stock_entry(source_name, target_doc=None):
	from erpnext.stock.doctype.material_request.material_request import make_stock_entry

	target = make_stock_entry(source_name, target_doc)
	enforce_source_batches(target)
	target.calculate_rate_and_amount(raise_error_if_no_rate=False)
	return target


@frappe.whitelist()
def from_subcontracting_receipt(source_name, target_doc=None, args=None):
	return pull_rows("Subcontracting Receipt", source_name, target_doc, args)


@frappe.whitelist()
def from_purchase_receipt(source_name, target_doc=None, args=None):
	return pull_rows("Purchase Receipt", source_name, target_doc, args)


@frappe.whitelist()
def from_production_request(source_name, target_doc=None, args=None):
	return pull_rows("Material Request", source_name, target_doc, args)


def pull_rows(doctype, name, target_doc, args):
	source = frappe.get_doc(doctype, name)
	source.check_permission("read")
	if isinstance(target_doc, str):
		target_doc = frappe.parse_json(target_doc)
	if isinstance(target_doc, dict):
		if target_doc.get("doctype") != "Stock Entry":
			frappe.throw(_("Expected a Stock Entry."))
		target_doc = frappe.get_doc(target_doc)
	target = target_doc or frappe.new_doc("Stock Entry")
	target.check_permission("create" if target.is_new() else "write")
	if target.doctype != "Stock Entry" or target.docstatus or source.docstatus != 1 or source.get("is_return"):
		frappe.throw(_("Select a submitted source document and a draft Stock Entry."))
	if target.company and target.company != source.company:
		frappe.throw(_("Source and Stock Entry must belong to the same company."))
	if doctype == "Material Request" and (source.material_request_type != "Manufacture" or source.status == "Stopped"):
		frappe.throw(_("Select an active Manufacture Material Request."))
	target.company = source.company
	target.purpose = target.purpose or "Material Transfer"
	if target.purpose not in SOURCE_PURPOSES:
		frappe.throw(_("Choose Material Issue, Material Transfer, or Material Transfer for Manufacture."))
	if not target.stock_entry_type:
		target.set_stock_entry_type()

	from cardmasters_app.cardmasters_app.services.delegation_progress import (
		dispatch_warehouses, is_delegated_request,
	)

	delegated = doctype == "Material Request" and is_delegated_request(source) and target.purpose == "Material Transfer"
	if delegated:
		sources = dispatch_warehouses(source.custom_production_branch)
		if target.outgoing_stock_entry or (target.from_warehouse and target.from_warehouse not in sources):
			frappe.throw(_("Start a dispatch from the producing branch {0}.").format(source.custom_production_branch))
		if target.to_warehouse and frappe.get_cached_value("Warehouse", target.to_warehouse, "warehouse_type") != "Transit":
			frappe.throw(_("Choose a Transit destination for the delegated dispatch."))
		if not target.add_to_transit and any(row.item_code for row in target.items):
			frappe.throw(_("Enable Add to Transit before adding a delegation to this transfer."))
		target.add_to_transit = 1
		if not target.to_warehouse:
			transit = frappe.get_all("Warehouse", filters=dict(company=source.company, is_group=0,
				disabled=0, warehouse_type="Transit"), pluck="name", limit=2)
			if len(transit) == 1:
				target.to_warehouse = transit[0]

	selected = set((frappe.parse_json(args) or {}).get("filtered_children") or [])
	added = 0
	source_field = SOURCE_ROW_FIELDS[doctype]
	reserved, already_pulled, pulled_batches = draft_allocations(target, source_field)
	for item in source.items:
		if (selected and item.name not in selected) or item.qty <= 0:
			continue
		if not frappe.get_cached_value("Item", item.item_code, "is_stock_item"):
			continue
		qty = flt(item.qty) * flt(item.conversion_factor or 1)
		warehouse = target.from_warehouse or item.warehouse
		allocations = {None: qty}
		remaining = qty - already_pulled.get(item.name, 0)
		if remaining <= 0:
			continue
		references = {}
		if doctype == "Purchase Receipt":
			references = {"reference_purchase_receipt": name, source_field: item.name}
			if frappe.get_cached_value("Item", item.item_code, "has_batch_no"):
				allocations = receipt_batches(item)
		elif doctype == "Subcontracting Receipt":
			references = {"custom_subcontracting_receipt": name, "custom_subcontracting_receipt_item": item.name}
			if frappe.get_cached_value("Item", item.item_code, "has_batch_no"):
				allocations = receipt_batches(item)
				if not allocations or abs(sum(allocations.values()) - qty) > 0.000001:
					frappe.throw(_("Receipt row {0} has no complete accepted batch allocation.").format(item.idx))
		else:
			references = {"material_request": name, "material_request_item": item.name}
			if frappe.get_cached_value("Item", item.item_code, "has_batch_no"):
				batch = request_batch(name, item.name, item.item_code)
				allocations = {batch: qty}
				warehouse = target.from_warehouse or get_batch_source_warehouse(
					batch, qty, source.company, allowed_warehouses=sources if delegated else None
				)

		# Keep available purchase-receipt batches as a preference. The remainder
		# may use ERPNext's normal outward selection.
		mapped_qty = 0
		if doctype == "Purchase Receipt":
			allocations[None] = qty
		for batch, allocated in allocations.items():
			if batch:
				allocated -= pulled_batches.get((item.name, batch), 0)
			allocated = min(allocated, remaining - mapped_qty)
			if allocated <= 0:
				continue
			if batch:
				if not warehouse:
					continue
				available = get_batch_qty(batch_no=batch, warehouse=warehouse, item_code=item.item_code,
					posting_date=target.posting_date, posting_time=target.posting_time)
				key = (warehouse, batch)
				allocated = min(allocated, flt(available) - reserved.get(key, 0))
				if allocated <= 0:
					continue
				reserved[key] = reserved.get(key, 0) + allocated
			if doctype == "Subcontracting Receipt":
				references["custom_receipt_batch_no"] = batch
			target.append("items", {
				**references, "item_code": item.item_code, "item_name": item.item_name,
				"description": item.description, "stock_uom": item.stock_uom, "uom": item.stock_uom,
				"qty": allocated, "conversion_factor": 1, "s_warehouse": warehouse,
				"t_warehouse": target.to_warehouse if target.purpose in TRANSFER_PURPOSES else None,
				"batch_no": batch, "use_serial_batch_fields": int(bool(batch)),
			})
			added += 1
			mapped_qty += allocated
	if not added:
		frappe.throw(_("No available stock rows to pull from {0} for the selected warehouse and batches.").format(name))
	target.set_transfer_qty()
	target.set_actual_qty()
	target.calculate_rate_and_amount(raise_error_if_no_rate=False)
	return target


def draft_allocations(target, source_field):
	reserved = {}
	already_pulled = {}
	pulled_batches = {}
	for existing in target.items:
		qty = flt(existing.qty) * flt(existing.conversion_factor or 1)
		if existing.get(source_field):
			detail = existing.get(source_field)
			already_pulled[detail] = already_pulled.get(detail, 0) + qty
		if existing.serial_and_batch_bundle and frappe.get_cached_value("Item", existing.item_code, "has_batch_no"):
			batches = bundle_quantities(existing.serial_and_batch_bundle)
		else:
			batches = {existing.batch_no: qty}
		for batch, held in batches.items():
			if existing.get(source_field):
				source_key = (existing.get(source_field), batch)
				pulled_batches[source_key] = pulled_batches.get(source_key, 0) + held
			key = (existing.s_warehouse or target.from_warehouse, batch)
			reserved[key] = reserved.get(key, 0) + held
	return reserved, already_pulled, pulled_batches


@frappe.whitelist()
def make_stock_in_entry(source_name, target_doc=None):
	"""ERPNext defaults transit receipts to the MR production warehouse."""
	from erpnext.stock.doctype.stock_entry.stock_entry import make_stock_in_entry as make_receipt
	from cardmasters_app.cardmasters_app.services.delegation_progress import dispatch_requests

	doc = make_receipt(source_name, target_doc)
	requests = dispatch_requests(source_name)
	for row in doc.items:
		if row.ste_detail in requests and row.against_stock_entry == source_name:
			row.t_warehouse = requests[row.ste_detail].destination
	return doc
