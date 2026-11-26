import frappe
from frappe import _
from frappe.utils import flt, nowdate


EDITABLE_OPERATION_FIELDS = (
    "operation",
    "workstation_type",
    "workstation",
    "sequence_id",
    "description",
    "time_in_mins",
    "batch_size",
)

PARENT_WORK_ORDER_FIELD = "custom_parent_work_order"


def get_linked_stock_work_orders(docname):
    if not docname:
        frappe.throw(_("Work Order is required."))

    parent_work_order = frappe.get_doc("Work Order", docname)
    parent_work_order.check_permission("read")

    return frappe.get_list(
        "Work Order",
        filters={PARENT_WORK_ORDER_FIELD: parent_work_order.name},
        fields=[
            "name",
            "item_name",
            "qty",
            "status",
            "workflow_state",
            "custom_particulars",
        ],
        order_by="creation asc",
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
        for fieldname in EDITABLE_OPERATION_FIELDS:
            row.set(fieldname, values.get(fieldname))
        row.batch_size = flt(row.batch_size) or 1
        row.idx = index
        updated_rows.append(row)

    doc.set("operations", updated_rows)


def update_work_order_details(docname, qty, item_specifics=None, particulars=None, operations=None):
    # 1. Load the document and basic variables
    doc = frappe.get_doc("Work Order", docname)
    doc.check_permission("write")

    qty = flt(qty)
    old_qty = flt(doc.qty)
    if qty <= 0:
        frappe.throw(_("Quantity must be greater than 0."))
    
    # Check if materials have already been transferred (greater than 0)
    current_transferred = float(doc.material_transferred_for_manufacturing or 0)
    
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
        old_operation_count = len(doc.get("operations") or [])
        update_work_order_operations(doc, operations)
        new_operation_count = len(doc.get("operations") or [])
        changes.append(
            f"Operations updated ({old_operation_count} to {new_operation_count} rows)"
        )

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
        
        changes.append(f"Qty from {old_qty} to {qty}")

    # --- UPDATE EXISTING STOCK ENTRIES ---
    stock_entries = frappe.get_all("Stock Entry", 
        filters={"work_order": docname, "docstatus": 1, "stock_entry_type": "Material Transfer for Manufacture"}, 
        order_by="creation asc")
    
    if stock_entries:
        for i, entry in enumerate(stock_entries):
            new_fg_qty = qty if i == 0 else 0
            frappe.db.set_value("Stock Entry", entry.name, "fg_completed_qty", new_fg_qty)
            

    # --- UPDATE CUSTOM FIELDS AND OPERATIONS ---
    doc.custom_item_specifics = item_specifics or ""
    doc.custom_particulars = particulars or ""

    if operations is not None:
        # Work Orders are submitted when this action is available. Explicitly allow
        # the controlled child-table update while retaining normal Work Order validation.
        doc.flags.ignore_validate_update_after_submit = True
        doc.save(ignore_permissions=True)
    else:
        frappe.db.set_value("Work Order", docname, {
            "custom_item_specifics": doc.custom_item_specifics,
            "custom_particulars": doc.custom_particulars
        })

    # --- REFRESH & CACHE CLEAR ---
    if changes or item_specifics is not None or particulars is not None:
        change_summary = ", ".join(changes) or "Work Order details"
        doc.add_comment("Edit", text=f"Updated: {change_summary}")
        frappe.clear_cache(doctype="Work Order")
        frappe.clear_document_cache("Work Order", docname)
    
    return "Success"
