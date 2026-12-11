import frappe
from frappe import _
from bs4 import BeautifulSoup
from frappe.utils import escape_html, flt, nowdate

from cardmasters_app.cardmasters_app.services.particulars import prepare_particulars


EDITABLE_OPERATION_FIELDS = (
    "operation",
    "workstation_type",
    "workstation",
    "sequence_id",
    "description",
    "time_in_mins",
    "batch_size",
)

def get_damages_and_returns_defaults(docname):
    if not docname:
        frappe.throw(_("Work Order is required."))

    doc = frappe.get_doc("Work Order", docname)
    doc.check_permission("read")

    rows = []
    finished_batch = None

    if doc.get("custom_batch"):
        finished_batch = doc.custom_batch
    elif doc.sales_order and doc.sales_order_item and doc.production_item:
        from cardmasters_app.cardmasters_app.services.batch_handler import (
            resolve_sales_order_batch,
        )

        finished_batch = resolve_sales_order_batch(
            doc.sales_order,
            doc.sales_order_item,
            doc.production_item,
            doc.get("custom_item_specifics"),
        )

    if doc.production_item and finished_batch:
        rows.append({
            "item_code": doc.production_item,
            "item_name": doc.item_name or frappe.db.get_value("Item", doc.production_item, "item_name"),
            "quantity": flt(doc.qty),
            "batch": finished_batch,
            "uom": doc.stock_uom,
        })

    transfer_entries = frappe.get_all(
        "Stock Entry",
        filters={
            "work_order": doc.name,
            "docstatus": 1,
            "stock_entry_type": "Material Transfer for Manufacture",
        },
        pluck="name",
        order_by="posting_date asc, posting_time asc, creation asc",
    )

    if transfer_entries:
        transferred_rows = frappe.get_all(
            "Stock Entry Detail",
            filters={"parent": ["in", transfer_entries]},
            fields=["item_code", "item_name", "qty", "batch_no", "uom", "stock_uom"],
            order_by="parent asc, idx asc",
        )

        grouped_rows = {}
        for row in transferred_rows:
            if not row.item_code:
                continue

            uom = row.uom or row.stock_uom
            key = (row.item_code, row.batch_no or "", uom or "")
            if key not in grouped_rows:
                grouped_rows[key] = {
                    "item_code": row.item_code,
                    "item_name": row.item_name or frappe.db.get_value("Item", row.item_code, "item_name"),
                    "quantity": 0,
                    "batch": row.batch_no,
                    "uom": uom,
                }

            grouped_rows[key]["quantity"] += flt(row.qty)

        rows.extend(grouped_rows.values())

    existing_damages_and_returns = frappe.get_all(
        "Damages and Returns",
        filters={
            "work_order": doc.name,
            "docstatus": ["<", 2],
        },
        pluck="name",
        order_by="creation asc",
    )

    return {
        "work_order": doc.name,
        "date": nowdate(),
        "date_of_damage_or_return": nowdate(),
        "damaged_or_returned_item": rows,
        "existing_damages_and_returns": existing_damages_and_returns,
    }


def get_repack_damage_stock_entry_defaults(docname):
    if not docname:
        frappe.throw(_("Work Order is required."))

    doc = frappe.get_doc("Work Order", docname)
    doc.check_permission("read")

    if not frappe.has_permission("Stock Entry", "create"):
        frappe.throw(_("You do not have permission to create Stock Entry."))

    if not doc.production_item:
        frappe.throw(_("Work Order {0} does not have a production item.").format(frappe.bold(doc.name)))

    settings = frappe.db.get_value(
        "Cardmasters Company Settings",
        doc.company,
        ["damage_warehouse"],
        as_dict=True,
    )
    if not settings:
        frappe.throw(
            _("Cardmasters Company Settings is required for Company {0}.").format(
                frappe.bold(doc.company)
            )
        )
    if not settings.damage_warehouse:
        frappe.throw(
            _("Damage Warehouse is required in Cardmasters Company Settings for Company {0}.").format(
                frappe.bold(doc.company)
            )
        )

    item_name, stock_uom = frappe.db.get_value(
        "Item",
        doc.production_item,
        ["item_name", "stock_uom"],
    ) or (None, None)

    return {
        "company": doc.company,
        "work_order": doc.name,
        "sales_order": doc.sales_order,
        "production_item": doc.production_item,
        "item_name": doc.item_name or item_name,
        "qty": flt(doc.qty),
        "stock_uom": doc.stock_uom or stock_uom,
        "damage_warehouse": settings.damage_warehouse,
    }


def update_work_order_operations(doc, operations):
    """Apply user-editable operation values without accepting child rows from another Work Order."""
    operations = frappe.parse_json(operations)
    if not isinstance(operations, list):
        frappe.throw(_("Operations must be a list."))

    existing_rows = {row.name: row for row in doc.get("operations") or []}
    submitted_names = [
        row.get("operation_row_name")
        for row in operations
        if row.get("operation_row_name")
    ]
    if len(submitted_names) != len(set(submitted_names)):
        frappe.throw(_("The same operation row cannot be included more than once."))

    invalid_names = set(submitted_names) - set(existing_rows)
    if invalid_names:
        frappe.throw(_("One or more operation rows do not belong to this Work Order."))

    removed_names = set(existing_rows) - set(submitted_names)
    if removed_names:
        linked_job_cards = frappe.get_all(
            "Job Card",
            filters={
                "operation_id": ["in", list(removed_names)],
                "docstatus": ["<", 2],
            },
            pluck="name",
        )
        if linked_job_cards:
            frappe.throw(
                _("Operations linked to active Job Cards cannot be removed: {0}").format(
                    ", ".join(linked_job_cards)
                )
            )

    updated_rows = []
    for index, values in enumerate(operations, start=1):
        values = frappe._dict(values)
        if not values.operation:
            frappe.throw(_("Operation is required in row {0}.").format(index))
        if flt(values.time_in_mins) <= 0:
            frappe.throw(_("Operation Time must be greater than 0 in row {0}.").format(index))

        row = existing_rows.get(values.operation_row_name) or doc.append("operations", {})
        if "is_subcontracting_operation" in values:
            row.is_subcontracting_operation = values.is_subcontracting_operation
        elif row.operation != values.operation:
            row.is_subcontracting_operation = frappe.get_cached_value(
                "Operation", values.operation, "is_subcontracting_operation"
            )
        for fieldname in EDITABLE_OPERATION_FIELDS:
            row.set(fieldname, values.get(fieldname))
        row.batch_size = flt(row.batch_size) or 1
        row.idx = index
        updated_rows.append(row)

    doc.set("operations", updated_rows)


def _field_change(label, value):
    if value is None or value == "":
        return _("cleared {0}.").format(label)
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    text = str(value)
    if len(text) > 100:
        text = text[:99].rstrip() + "…"
    return _("changed the value of {0} to {1}.").format(label, escape_html(text))


def _operation_history(previous, rows):
    changes = []
    current_names = {row.name for row in rows}
    for name, old in previous.items():
        if name not in current_names:
            changes.append(_("removed operation {0} (row {1}).").format(escape_html(old.operation), old.idx))

    retained = [name for name in previous if name in current_names]
    current_order = [row.name for row in rows if row.name in previous]
    if current_order != retained:
        changes.append(_("changed the order of operations to {0}.").format(
            ", ".join(escape_html(row.operation) for row in rows)
        ))
    for row in rows:
        operation = escape_html(row.operation)
        if row.name not in previous:
            changes.append(_("added operation {0} (row {1}).").format(operation, row.idx))
            continue
        old = previous[row.name]
        current = row.get_valid_dict()
        for field in (*EDITABLE_OPERATION_FIELDS, "is_subcontracting_operation"):
            value = current.get(field)
            if (old.get(field) or "") == (value or ""):
                continue
            label = _("{0} in operation row {1} ({2})").format(
                _(row.meta.get_label(field)), row.idx, operation
            )
            if field == "is_subcontracting_operation":
                value = _("Yes") if value else _("No")
            changes.append(_field_change(label, value))
    return changes


def update_work_order_details(docname, qty, item_specifics=None, particulars=None, operations=None, confirmed_produced_qty=None):
    # 1. Load the document and basic variables
    doc = frappe.get_doc("Work Order", docname, for_update=True)
    doc.check_permission("write")

    qty = flt(qty)
    old_qty = flt(doc.qty)
    if qty <= 0:
        frappe.throw(_("Quantity must be greater than 0."))
    
    # Check if materials have already been transferred (greater than 0)
    current_transferred = float(doc.material_transferred_for_manufacturing or 0)
    
    submitted_qty_change = doc.docstatus == 1 and qty != old_qty
    if submitted_qty_change:
        precision = doc.precision("qty")
        produced = flt(doc.get_transferred_or_manufactured_qty("Manufacture"), precision)
        if produced > flt(qty, precision) and flt(confirmed_produced_qty, precision) != produced:
            return {
                "confirmation_required": True,
                "produced_qty": produced,
                "message": _("{0} units have already been manufactured. Updating the Work Order to {1} "
                             "will put production {2} units over the revised quantity. Continue?").format(
                    produced, qty, flt(produced - qty, precision)
                ),
            }

        # ERPNext's aggregate queries use the transaction snapshot. If a sibling
        # edit committed while we waited for the lock, that snapshot is stale.
        for doctype, name in (("Material Request", doc.material_request), ("Sales Order Item", doc.sales_order_item),
                              ("Production Plan", doc.production_plan)):
            if name:
                snapshot = frappe.db.get_value(doctype, name, "modified")
                current = frappe.db.get_value(doctype, name, "modified", for_update=True)
                if snapshot != current:
                    frappe.throw(_("{0} changed during this update. Please retry.").format(_(doctype)))

    # --- VALIDATION AGAINST SALES ORDER ---
    if doc.sales_order and doc.sales_order_item:
        so_qty = frappe.db.get_value("Sales Order Item", doc.sales_order_item, "qty")
        other_wo_qty = frappe.db.get_value("Work Order", 
            {"sales_order_item": doc.sales_order_item, "name": ["!=", docname], "docstatus": ["!=", 2]}, 
            "sum(qty)") or 0
        
        if (other_wo_qty + qty) > so_qty:
            frappe.throw(_("Total Work Order quantity ({0}) would exceed Sales Order quantity ({1})")
                         .format(other_wo_qty + qty, so_qty))

    changes = []

    if operations is not None:
        previous_operations = {row.name: row.get_valid_dict() for row in doc.operations}
        update_work_order_operations(doc, operations)

    # --- UPDATE QUANTITY & CHILD BOM ITEMS ---
    if qty != old_qty:
        # Update Header Qty
        if operations is not None:
            doc.qty = qty
        else:
            frappe.db.set_value("Work Order", docname, "qty", qty, update_modified=True)
        
        # --- CONDITIONAL TRANSFER UPDATE ---
        # If materials were already transferred, update the tracking field to match new qty
        if current_transferred > 0:
            if operations is not None:
                doc.material_transferred_for_manufacturing = qty
            else:
                frappe.db.set_value("Work Order", docname, "material_transferred_for_manufacturing", qty)
        
        # Update Child Table (Required Items)
        for item in doc.required_items:
            # Calculate new proportional required quantity
            new_req_qty = (item.required_qty / old_qty) * qty
            
            update_dict = {"required_qty": new_req_qty}
            
            # If header transfer qty was > 0, update the row's transferred_qty as well
            # if current_transferred > 0:
            #     update_dict["transferred_qty"] = new_req_qty
                
            if operations is not None:
                item.required_qty = new_req_qty
            else:
                frappe.db.set_value("Work Order Item", item.name, update_dict)
        
        changes.append(_field_change(_("Quantity"), qty))

    # --- UPDATE EXISTING STOCK ENTRIES ---
    stock_entries = frappe.get_all("Stock Entry", 
        filters={"work_order": docname, "docstatus": 1, "stock_entry_type": "Material Transfer for Manufacture"}, 
        order_by="creation asc")
    
    if stock_entries:
        for i, entry in enumerate(stock_entries):
            new_fg_qty = qty if i == 0 else 0
            frappe.db.set_value("Stock Entry", entry.name, "fg_completed_qty", new_fg_qty)
            

    # --- UPDATE CUSTOM FIELDS AND OPERATIONS ---
    old_specifics = doc.custom_item_specifics or ""
    old_particulars = doc.custom_particulars or ""
    doc.custom_item_specifics = item_specifics or ""
    doc.custom_particulars = particulars or ""

    if operations is not None:
        # Work Orders are submitted when this action is available. Explicitly allow
        # the controlled child-table update while retaining normal Work Order validation.
        doc.flags.ignore_validate_update_after_submit = True
        doc.save(ignore_permissions=True)
        changes.extend(_operation_history(previous_operations, doc.operations))
    else:
        doc.custom_particulars = prepare_particulars(doc, doc.custom_particulars)
        frappe.db.set_value("Work Order", docname, {
            "custom_item_specifics": doc.custom_item_specifics,
            "custom_particulars": doc.custom_particulars
        })

    if submitted_qty_change:
        doc.reload()
        status = doc.get_status()
        if status != doc.status and doc.status not in ("Closed", "Stopped"):
            doc.db_set("status", status)
        doc.update_completed_qty_in_material_request()
        if doc.production_plan and frappe.db.exists(
            "Production Plan Item Reference", {"parent": doc.production_plan}
        ):
            doc.update_work_order_qty_in_combined_so()
        elif doc.sales_order and doc.sales_order_item:
            doc.update_work_order_qty_in_so()
        doc.update_ordered_qty()
        doc.update_reserved_qty_for_production()
        doc.update_planned_qty()

    if old_specifics != (doc.custom_item_specifics or ""):
        changes.append(_field_change(_("Item Specifics"), doc.custom_item_specifics))
    if old_particulars != (doc.custom_particulars or ""):
        before, after = (BeautifulSoup(value or "", "html.parser") for value in (old_particulars, doc.custom_particulars))
        text = after.get_text(" ", strip=True)
        if before.get_text(" ", strip=True) != text and (text or not after.find("img")):
            changes.append(_field_change(_("Particulars"), text))
        elif before.get_text(strip=True) or text or before.find("img") or after.find("img"):
            changes.append(_("updated Particulars.") if text or after.find("img") else _("cleared Particulars."))

    for change in changes:
        doc.add_comment("Info", text=f'<span class="cm-work-order-update">{change}</span>')

    if changes or item_specifics is not None or particulars is not None:
        frappe.clear_cache(doctype="Work Order")
        frappe.clear_document_cache("Work Order", docname)
    
    return "Success"
