import frappe
from frappe import _
from frappe.utils import nowdate

from .procurement_source import ProcurementSources, is_retail

# ---------------------------------------------------------------------------
# CONSTANTS
# ---------------------------------------------------------------------------

BATCH_NAME_MAX_LEN = 100
IDENTITY_SOURCE_SYSTEM = "system_generated"
IDENTITY_SOURCE_LEGACY = "legacy_unresolved"
RECEIVED_DATE_STOCK_ENTRY_TYPES = {"Manufacture", "Repack", "Material Transfer for Manufacture"}


# ---------------------------------------------------------------------------
# INTERNAL HELPERS
# ---------------------------------------------------------------------------

def _build_new_batch_name(so_name: str, soi_docname: str) -> str:
	"""
	Construct the canonical batch name: {DOCUMENT_ID}_{DOCUMENT_ITEM_ID}.

	Raises a descriptive hard error if the result would exceed
	ERPNext's 100-character Batch.name limit.

	Examples
	--------
	>>> _build_new_batch_name("SO-043680", "SOI-1238")
	'SO-043680_SOI-1238'
	"""
	name = f"{so_name}_{soi_docname}"
	if len(name) > BATCH_NAME_MAX_LEN:
		frappe.throw(
			_(
				"Cannot create batch: constructed name '{0}' is {1} characters, "
				"which exceeds ERPNext's 100-character Batch.name limit. "
				"Check the Document ID and Document Item ID."
			).format(name, len(name)),
			title=_("Batch Name Too Long"),
		)
	return name


def procurement_batch(source, *, create=False):
	"""Use the resolved SO or independent Purchase MR line as the batch identity."""
	if not frappe.get_cached_value("Item", source.item_code, "has_batch_no"):
		frappe.throw(_("Enable batch tracking on Procurement Service Item {0}.").format(source.item_code))

	batch_id = _build_new_batch_name(source.parent, source.name)
	if create:
		# Serialize competing first receipts of the same source line.
		code = frappe.db.get_value(
			source.doctype, {"parent": source.parent, "name": source.name, "docstatus": 1},
			"item_code", for_update=True,
		)
		if code != source.item_code:
			frappe.throw(_("The procurement source changed. Reload the document."))
	item = frappe.db.get_value("Batch", batch_id, "item", for_update=create)
	if item == source.item_code:
		return batch_id
	if item or not create:
		frappe.throw(_("Expected batch {0} for item {1}.").format(batch_id, source.item_code))

	values = {
		"doctype": "Batch", "batch_id": batch_id, "item": source.item_code,
		"custom_identity_source": IDENTITY_SOURCE_SYSTEM,
	}
	if source.doctype == "Sales Order Item":
		values.update(custom_sales_order=source.parent, custom_sales_order_item=source.name)
	frappe.get_doc(values).insert(ignore_permissions=True)
	return batch_id


def _original_receipt_batch(original, row):
	# Reversals must still work after closure or a change to the original demand.
	bundle = (
		original.rejected_serial_and_batch_bundle
		if row.return_qty_from_rejected_warehouse
		else original.serial_and_batch_bundle
	)
	if bundle:
		batches = set(frappe.get_all("Serial and Batch Entry", filters={"parent": bundle}, pluck="batch_no"))
		if len(batches) == 1 and all(batches):
			return batches.pop()
	elif original.batch_no:
		return original.batch_no
	frappe.throw(_("Row {0}: Cannot identify the original receipt batch.").format(row.idx))


def assign_procurement_batches(doc, method=None):
	receipt = doc.doctype == "Purchase Receipt"
	if doc.is_return and not receipt:
		return
	sources = ProcurementSources(doc.company)
	for row in doc.items:
		retail = is_retail(row.item_code)
		if receipt:
			source = sources.receipt(doc, row, retail=retail)
			if not retail:
				continue
			batch_id = _original_receipt_batch(source, row) if doc.is_return else procurement_batch(source, create=True)
			_validate_receipt_batch_allocation(row, batch_id)
		else:
			if not retail:
				continue
			source = sources.delivery(row)
			batch_id = procurement_batch(source)
			if row.batch_no and row.batch_no != batch_id:
				frappe.throw(_("Row {0} requires batch {1}.").format(row.idx, batch_id))
			if row.serial_and_batch_bundle:
				batches = frappe.get_all("Serial and Batch Entry", filters={"parent": row.serial_and_batch_bundle}, pluck="batch_no")
				if set(batches) != {batch_id}:
					frappe.throw(_("Row {0} requires batch {1} in its bundle.").format(row.idx, batch_id))
		if not (row.serial_and_batch_bundle or row.get("rejected_serial_and_batch_bundle")):
			row.batch_no = batch_id
			row.use_serial_batch_fields = 1


def assign_subcontracting_receipt_batches(doc, method=None):
	"""First inward receipt creates the order-line batch; later receipts reuse it."""
	if doc.is_return:
		return

	for row in doc.items:
		if row.is_scrap_item or not (row.subcontracting_order or row.subcontracting_order_item):
			continue
		if not frappe.get_cached_value("Item", row.item_code, "has_batch_no"):
			continue

		# Serialize partial receipts for the same line, including its first batch creation.
		order_item = frappe.db.get_value(
			"Subcontracting Order Item",
			{"name": row.subcontracting_order_item, "parent": row.subcontracting_order, "docstatus": 1},
			["item_code", "custom_batch_no"], as_dict=True, for_update=True,
		)
		if not order_item or order_item.item_code != row.item_code:
			frappe.throw(_("Row {0}: The finished good must match its submitted Subcontracting Order item.").format(row.idx))

		batch_id = _build_new_batch_name(row.subcontracting_order, row.subcontracting_order_item)
		_validate_receipt_batch_allocation(row, batch_id)
		existing = frappe.db.get_value(
			"Batch", batch_id, ["item", "custom_subcontracting_order"], as_dict=True, for_update=True
		)
		if existing:
			if existing.item != row.item_code or existing.custom_subcontracting_order != row.subcontracting_order:
				frappe.throw(_("Batch {0} already exists for a different item or source.").format(frappe.bold(batch_id)))
		else:
			frappe.get_doc({
				"doctype": "Batch",
				"batch_id": batch_id,
				"item": row.item_code,
				"custom_subcontracting_order": row.subcontracting_order,
			}).insert(ignore_permissions=True)

		if not (row.serial_and_batch_bundle or row.rejected_serial_and_batch_bundle):
			# ERPNext builds the accepted/rejected bundles and posts stock on submission.
			row.batch_no = batch_id
			row.use_serial_batch_fields = 1

		if order_item.custom_batch_no != batch_id:
			frappe.db.set_value("Subcontracting Order Item", row.subcontracting_order_item,
				"custom_batch_no", batch_id, update_modified=False)
			frappe.clear_document_cache("Subcontracting Order", row.subcontracting_order)


def _validate_receipt_batch_allocation(row, batch_id):
	if row.batch_no and row.batch_no != batch_id:
		frappe.throw(_("Row {0}: The batch for this order item is {1}.").format(row.idx, frappe.bold(batch_id)))

	if not (row.serial_and_batch_bundle or row.rejected_serial_and_batch_bundle):
		return
	allocations = (
		(row.qty, row.serial_and_batch_bundle),
		(row.rejected_qty, row.rejected_serial_and_batch_bundle),
	)
	for qty, bundle in allocations:
		if not qty and not bundle:
			continue
		if bundle:
			batches = frappe.get_all("Serial and Batch Entry", filters={"parent": bundle}, pluck="batch_no")
			if set(batches) == {batch_id}:
				continue
		frappe.throw(
			_("Row {0}: Use batch {1} for each received quantity or clear the bundles for automatic assignment.").format(
				row.idx, frappe.bold(batch_id)
			)
		)


def _get_stock_entry_type(doc) -> str:
	return (getattr(doc, "stock_entry_type", None) or getattr(doc, "purpose", None) or "").strip()


def _get_batch_work_order(doc) -> str:
	entry_type = _get_stock_entry_type(doc)
	if entry_type == "Repack":
		return getattr(doc, "custom_work_order_for_repack", None) or getattr(doc, "work_order", None)

	return getattr(doc, "work_order", None)


def _has_field(doctype: str, fieldname: str) -> bool:
	return bool(frappe.get_meta(doctype).has_field(fieldname))


def get_batch_source_warehouse(batch_no, required_qty, company=None, allowed_warehouses=None):
	"""Choose the largest positive batch holding, preferring one that covers the row quantity."""
	if not batch_no:
		return None

	from erpnext.stock.doctype.batch.batch import get_batch_qty

	holdings = [
		row for row in (get_batch_qty(batch_no=batch_no) or [])
		if row.get("warehouse")
		and (allowed_warehouses is None or row.get("warehouse") in allowed_warehouses)
		and (row.get("qty") or 0) > 0
		and (
			not company
			or frappe.get_cached_value("Warehouse", row.get("warehouse"), "company") == company
		)
	]
	if not holdings:
		return None

	sufficient = [row for row in holdings if row.get("qty", 0) >= required_qty]
	candidates = sufficient or holdings
	return max(candidates, key=lambda row: row.get("qty", 0)).get("warehouse")


def _set_doc_field_if_exists(doc, fieldname: str, value):
	if not _has_field(doc.doctype, fieldname):
		return

	doc.set(fieldname, value)
	if doc.name and doc.docstatus != 0 and frappe.db.exists(doc.doctype, doc.name):
		doc.db_set(fieldname, value, update_modified=False)


def _append_batch_work_order(batch_name: str, work_order: str, wo_qty: float):
	if not work_order:
		return

	if frappe.db.exists(
		"Batch Work Order",
		{
			"parent": batch_name,
			"parenttype": "Batch",
			"parentfield": "custom_work_orders",
			"work_order": work_order,
		},
	):
		return

	frappe.db.sql(
		"""
		INSERT INTO `tabBatch Work Order`
			(name, parent, parenttype, parentfield,
			 work_order, qty)
		VALUES
			(%s, %s, 'Batch', 'custom_work_orders',
			 %s, %s)
		""",
		(
			frappe.generate_hash(length=10),
			batch_name,
			work_order,
			wo_qty,
		),
	)


def autofill_work_order_batch_source_fields(doc, method=None):
	"""
	Fill the draft Work Order batch identity source fields.

	This does not create a Batch and intentionally leaves custom_batch blank.
	"""
	if doc.get("sales_order") and not doc.get("custom_production_type"):
		_set_doc_field_if_exists(doc, "custom_production_type", "Make to Order")

	if doc.get("sales_order") and not doc.get("custom_document"):
		_set_doc_field_if_exists(doc, "custom_document", "Sales Order")

	if doc.get("sales_order") and not doc.get("custom_document_id"):
		_set_doc_field_if_exists(doc, "custom_document_id", doc.sales_order)

	if doc.get("sales_order_item") and not doc.get("custom_document_item_id"):
		_set_doc_field_if_exists(
			doc,
			"custom_document_item_id",
			doc.sales_order_item,
		)


def _validate_work_order_batch_source(
	doc,
	source_doctype: str,
	document_id: str,
	document_item_id: str,
):
	if not source_doctype and not document_id and not document_item_id:
		return

	if not source_doctype or not document_id or not document_item_id:
		frappe.throw(
			_("Document, Document ID, and Document Item ID are required to create a batch for Work Order {0}.")
			.format(doc.name)
		)

	if source_doctype == "Sales Order":
		if not frappe.db.exists("Sales Order", document_id):
			frappe.throw(_("Sales Order {0} does not exist.").format(frappe.bold(document_id)))

		if not frappe.db.exists(
			"Sales Order Item",
			{
				"name": document_item_id,
				"parent": document_id,
			},
		):
			frappe.throw(
				_("Document Item ID {0} is not an item row on Sales Order {1}.")
				.format(frappe.bold(document_item_id), frappe.bold(document_id))
			)
		return

	if source_doctype == "Material Request":
		if not frappe.db.exists("Material Request", document_id):
			frappe.throw(_("Material Request {0} does not exist.").format(frappe.bold(document_id)))

		if not frappe.db.exists(
			"Material Request Item",
			{
				"name": document_item_id,
				"parent": document_id,
			},
		):
			frappe.throw(
				_("Document Item ID {0} is not an item row on Material Request {1}.")
				.format(frappe.bold(document_item_id), frappe.bold(document_id))
			)
		return

	frappe.throw(
		_("Document {0} is not supported for Work Order batch creation.")
		.format(frappe.bold(source_doctype))
	)


def resolve_sales_order_batch(so_name, so_detail, item_code):
	"""Resolve a Sales Order Item batch without creating one."""
	work_order_batch = None
	if so_name and so_detail and _has_field("Work Order", "custom_batch"):
		work_orders = frappe.get_all(
			"Work Order",
			filters={
				"sales_order": so_name,
				"sales_order_item": so_detail,
				"production_item": item_code,
				"docstatus": ["<", 2],
				"custom_batch": ["!=", ""],
			},
			fields=["custom_batch"],
			order_by="creation asc",
			limit=1,
		)
		work_order_batch = work_orders[0].custom_batch if work_orders else None
	if work_order_batch:
		return work_order_batch

	new_batch_name = f"{so_name}_{so_detail}"
	found_batch = frappe.db.get_value("Batch", new_batch_name, "name")
	if found_batch:
		return found_batch

	# Historical batch names are frozen. Never guess from an item code shared by other rows.
	if "__CardmastersLegacyBatch" not in frappe.db.get_tables():
		return None
	rows = frappe.db.sql(
		"""SELECT b.name FROM `__CardmastersLegacyBatch` l
		   JOIN `tabBatch` b ON b.name=l.batch AND b.item=%s
		   WHERE l.sales_order_item=%s AND l.sales_order=%s""",
		(item_code, so_detail, so_name),
	)
	return rows[0][0] if rows else None


def resolve_material_request_batch(material_request, material_request_item, item_code):
	"""Resolve a Material Request Item batch without creating one."""
	work_order_batch = None
	if material_request and material_request_item and _has_field("Work Order", "custom_batch"):
		work_orders = frappe.get_all(
			"Work Order",
			filters={
				"material_request": material_request,
				"material_request_item": material_request_item,
				"production_item": item_code,
				"docstatus": ["<", 2],
				"custom_batch": ["!=", ""],
			},
			fields=["custom_batch"],
			order_by="creation asc",
			limit=1,
		)
		work_order_batch = work_orders[0].custom_batch if work_orders else None
	if work_order_batch:
		return work_order_batch

	batch_name = f"{material_request}_{material_request_item}"
	return frappe.db.get_value("Batch", batch_name, "name")


def _get_or_create_batch(
	batch_name: str,
	item_code: str,
	posting_date,
	so_name: str,
	soi_docname: str,
	work_order: str,
	wo_qty: float,
) -> str:
	"""
	Return an existing batch or create a new one with the new identity scheme.

	* Batch.name is set to batch_name (the canonical {SO}_{SOI} value).
	* custom_identity_source is always IDENTITY_SOURCE_SYSTEM for new batches.
	* Appends a row to custom_work_orders child table on create.

	On DuplicateEntryError (race condition), returns the already-existing name;
	the batch was created by a concurrent request.
	"""
	if not frappe.db.exists("Batch", batch_name):
		try:
			doc = frappe.get_doc(
				{
					"doctype": "Batch",
					"batch_id": batch_name,
					"item": item_code,
					"fifo_date": posting_date,
					# Convenience index fields (not the identity mechanism)
					"custom_sales_order": so_name,
					"custom_sales_order_item": soi_docname,
					"custom_identity_source": IDENTITY_SOURCE_SYSTEM,
					# Traceability child table
					"custom_work_orders": [
						{
							"work_order": work_order,
							"qty": wo_qty
						}
					],
				}
			)
			doc.insert(ignore_permissions=True)
		except frappe.DuplicateEntryError:
			pass

	_append_batch_work_order(batch_name, work_order, wo_qty)

	return batch_name


def create_or_assign_work_order_batch(doc, method=None):
	"""
	Create/resolve the document item batch when the Work Order is submitted.

	The Work Order owns the batch reference. Downstream Stock Entries should
	only copy Work Order.custom_batch and must not derive or create batches.
	"""
	if doc.get("custom_production_type") == "Make to Stock":
		_set_doc_field_if_exists(doc, "custom_batch", None)
		return

	source_doctype = (doc.get("custom_document") or "").strip()
	document_id = (doc.get("custom_document_id") or "").strip()
	document_item_id = (doc.get("custom_document_item_id") or "").strip()

	if not source_doctype and not document_id and not document_item_id:
		return

	_validate_work_order_batch_source(doc, source_doctype, document_id, document_item_id)

	if not source_doctype or not document_id or not document_item_id:
		return

	if not doc.production_item:
		frappe.throw(
			_("Work Order {0} does not have a production item. "
			  "Cannot create a batch.").format(doc.name)
		)

	batch_name = _build_new_batch_name(document_id, document_item_id)

	batch = _get_or_create_batch(
		batch_name=batch_name,
		item_code=doc.production_item,
		posting_date=doc.get("planned_start_date") or nowdate(),
		so_name=doc.sales_order if doc.sales_order == document_id else None,
		soi_docname=doc.sales_order_item if doc.sales_order_item == document_item_id else None,
		work_order=doc.name,
		wo_qty=doc.qty,
	)

	_set_doc_field_if_exists(doc, "custom_batch", batch)


# ---------------------------------------------------------------------------
# DELETED FUNCTIONS — explicitly removed per architectural decision
# ---------------------------------------------------------------------------
#
#   _find_existing_batch_by_convention(batch_name)
#       Removed: new batches are looked up directly by Batch.name.
#       No shim. No migration path.
#
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# STOCK ENTRY HOOK — Manufacture / Repack
# ---------------------------------------------------------------------------

def set_batch_no_for_fg_on_manufacture_entry(doc, method):
	"""Assign the WO batch after ERPNext marks finished rows on save and submit."""
	if doc.custom_batched != 1 or _get_stock_entry_type(doc) not in ("Manufacture", "Repack"):
		return

	work_order = _get_batch_work_order(doc)
	if not work_order:
		frappe.throw(_("Stock Entry must reference a Work Order"))

	wo = frappe.get_doc("Work Order", work_order)
	if wo.get("custom_production_type") == "Make to Stock":
		return

	batch_name = wo.get("custom_batch")
	if not batch_name:
		frappe.throw(
			_("Work Order {0} does not have a linked batch. "
			  "Create or repair the Work Order batch before making this Stock Entry.").format(wo.name)
		)

	# A delegated component and the new output can share the same generic Item Code.
	fg_rows = [
		row for row in doc.items
		if row.is_finished_item and not row.is_scrap_item
		and row.t_warehouse and not row.s_warehouse
		and row.item_code == wo.production_item
	]
	if not fg_rows:
		frappe.throw(_("Could not find the FG receipt row for {0}").format(wo.production_item))

	for row in fg_rows:
		if row.serial_and_batch_bundle:
			batches = frappe.get_all(
				"Serial and Batch Entry", filters={"parent": row.serial_and_batch_bundle}, pluck="batch_no"
			)
			if set(batches) != {batch_name} or (row.batch_no and row.batch_no != batch_name):
				frappe.throw(_("Row {0}: Finished goods require Work Order batch {1}.").format(row.idx, batch_name))
			continue

		row.batch_no = batch_name
		row.use_serial_batch_fields = 1


# ---------------------------------------------------------------------------
# DELIVERY NOTE HOOK
# ---------------------------------------------------------------------------

def set_batch_no_for_delivery_note(doc, method):
	"""
	Assign batches to Delivery Note items.

	Lookup strategy
	---------------------------------------------------------
	1. WORK ORDER BATCH PATH
	   Resolve the Sales Order Item to a non-cancelled Work Order and use its
	   custom_batch value. This is the canonical path after the WO-owned batch
	   remodel.

	2. DIRECT / LEGACY READ-ONLY FALLBACK
	   If no Work Order batch is available, read the canonical Batch.name
	   directly, then check the preserved historical row mapping.

	TODO: Remove the fallback once all open documents have Work Order custom_batch.

	Behavior on save (draft) vs submit
	------------------------------------
	- Batched unchecked → leave manually assigned batch numbers unchanged.
	- Missing batch on SAVE  → orange warning, does not block.
	- Missing batch on SUBMIT → hard error, blocks submission.
	"""
	if doc.get("is_return"):
		return
	
	if not doc.get("custom_batched"):
		return

	missing_or_unmatched = []

	for d in doc.items:
		item_code = d.get("item_code")
		if not item_code or frappe.get_cached_value("Item", item_code, "custom_procurement_service_item"):
			continue

		# Check whether the item requires batch tracking
		has_batch_no = d.get("has_batch_no")
		if has_batch_no is None:
			has_batch_no = frappe.get_cached_value("Item", item_code, "has_batch_no")

		if not has_batch_no:
			continue

		so_name = d.get("against_sales_order")
		if not so_name:
			continue

		so_detail = d.get("so_detail")  # Sales Order Item docname
		if not so_detail:
			continue

		# ------------------------------------------------------------------
		# Resolve the batch without creating one.
		# ------------------------------------------------------------------
		new_batch_name = f"{so_name}_{so_detail}"
		found_batch = resolve_sales_order_batch(
			so_name, so_detail, item_code
		)

		# ------------------------------------------------------------------
		# Assign or flag missing.
		# ------------------------------------------------------------------
		if found_batch:
			if d.batch_no != found_batch:
				d.batch_no = found_batch
				d.db_set("batch_no", found_batch)
		else:
			d.batch_no = None
			missing_or_unmatched.append(
				f"Row {d.idx}: {item_code}<br>"
				f"Sales Order: <b>{so_name}</b><br>"
				f"Expected Batch: {frappe.utils.escape_html(new_batch_name)}"
			)

	# ------------------------------------------------------------------
	# Conditional error / warning block
	# ------------------------------------------------------------------
	if missing_or_unmatched:
		error_content = (
			"The following items do not have a batch matching their Sales Order.<br>"
			"Ensure the items have been received/manufactured into the correct batch.<br><br>"
			+ "<br><hr><br>".join(missing_or_unmatched)
		)

		if doc.docstatus == 1:
			frappe.throw(
				f"<b>Submission Blocked:</b><br>{error_content}",
				title=_("Missing Required Batch"),
			)
		else:
			frappe.msgprint(
				f"<b>Batch Warning (Draft):</b><br>{error_content}",
				title=_("Batch Mismatch"),
				indicator="orange",
			)


# ---------------------------------------------------------------------------
# STOCK ENTRY HOOK — set received date (UNCHANGED)
# ---------------------------------------------------------------------------

def set_batch_received_date_on_population(doc, method):
	if doc.docstatus != 1:
		return

	entry_type = _get_stock_entry_type(doc)
	if entry_type == "Repack" and doc.custom_batched != 1:
		return

	if entry_type not in RECEIVED_DATE_STOCK_ENTRY_TYPES:
		return

	user_name = frappe.db.get_value("User", doc.modified_by, "full_name") or doc.modified_by

	for item in doc.items:
		if item.batch_no:
			current_date = frappe.db.get_value(
				"Batch", item.batch_no, "custom_date_received"
			)

			if not current_date:
				frappe.db.set_value(
					"Batch", item.batch_no, "custom_date_received", doc.posting_date
				)

				comment_text = (
					f"set received date set via {doc.doctype} <b>{doc.name}</b>"
				)
				batch_doc = frappe.get_doc("Batch", item.batch_no)
				batch_doc.add_comment("Info", comment_text)

def remove_sales_order_item_reference(doc, method):
	"""
	Triggered via 'on_trash' of Sales Order Item.
	Unlinks connected Batches if all Work Orders are cancelled 
	by clearing the 'custom_sales_order_item' field, and leaves an audit trail.
	"""
	active_work_orders = frappe.get_all(
		"Work Order",
		filters={
			"sales_order": doc.parent,
			"sales_order_item": doc.name,
			"docstatus": ["<", 2] 
		},
		limit=1,
		ignore_permissions=True
	)

	if active_work_orders:
		return

	linked_batches = frappe.get_all(
		"Batch", 
		filters={
			"custom_sales_order_item": doc.name
		},
		ignore_permissions=True
	)

	for batch in linked_batches:
		frappe.db.set_value("Batch", batch.name, "custom_sales_order_item", None)
		
		comment_text = f"**System Action:** Automatically unlinked from Sales Order **{doc.parent}** (Item: {doc.item_code}) because the item row was deleted."
		
		frappe.get_doc("Batch", batch.name).add_comment("Comment", comment_text)

def create_batch_on_sales_order_submission(doc, method=None):
	"""
	Triggered on Sales Order submission ('before_submit').
	Creates a Batch directly for items with 'custom_create_batch_in_sales_order' enabled on Item.
	"""
	for item in doc.items:
		if not item.item_code:
			continue

		item_flags = frappe.get_cached_value(
			"Item",
			item.item_code,
			["has_batch_no", "custom_create_batch_in_sales_order"],
			as_dict=True,
		) or {}

		# Only create a batch if BOTH checkboxes are enabled on the Item master
		if not item_flags.get("custom_create_batch_in_sales_order") or not item_flags.get("has_batch_no"):
			continue

		batch_name = f"{doc.name}_{item.name}"
		if len(batch_name) > BATCH_NAME_MAX_LEN:
			frappe.throw(
				_(
					"Cannot create batch: constructed name '{0}' is {1} characters, "
					"which exceeds ERPNext's 100-character Batch.name limit."
				).format(batch_name, len(batch_name)),
				title=_("Batch Name Too Long"),
			)

		if frappe.db.exists("Batch", batch_name):
			continue

		try:
			batch_doc = frappe.get_doc(
				{
					"doctype": "Batch",
					"batch_id": batch_name,
					"item": item.item_code,
					"custom_sales_order": doc.name,
					"custom_sales_order_item": item.name,
					"custom_identity_source": IDENTITY_SOURCE_SYSTEM,
				}
			)
			batch_doc.insert(ignore_permissions=True)
		except frappe.DuplicateEntryError:
			pass