import frappe

@frappe.whitelist()
def get_sales_return_work_order_items(delivery_note):
    """Return SO item IDs already covered by a saved Work Order for this return."""
    sales_return = frappe.get_doc("Delivery Note", delivery_note)
    sales_return.check_permission("read")
    if not sales_return.is_return or sales_return.docstatus != 1:
        frappe.throw("Work Orders can only be created from submitted sales returns.")

    # Include drafts and completed orders; only cancellation allows a replacement.
    # Query all matching orders so permissions cannot hide an existing backjob.
    return frappe.get_all(
        "Work Order",
        filters={
            "custom_sales_return_reference": sales_return.name,
            "docstatus": ["<", 2],
        },
        pluck="custom_document_item_id",
    )

@frappe.whitelist()
def update_work_order_details(docname, qty, particulars=None, operations=None, confirmed_produced_qty=None):
    from cardmasters_app.cardmasters_app.services.work_order import update_work_order_details as update_details
    return update_details(docname, qty, particulars, operations, confirmed_produced_qty)

@frappe.whitelist()
def get_damages_and_returns_defaults(docname):
    from cardmasters_app.cardmasters_app.services.work_order import get_damages_and_returns_defaults as get_defaults
    return get_defaults(docname)

@frappe.whitelist()
def get_repack_damage_stock_entry_defaults(docname):
    from cardmasters_app.cardmasters_app.services.work_order import get_repack_damage_stock_entry_defaults as get_defaults
    return get_defaults(docname)

@frappe.whitelist()
def get_sales_order_item_work_order_defaults(so_detail):
    if not so_detail:
        return {}

    return frappe.db.get_value(
        "Sales Order Item",
        so_detail,
        ["bom_no", "custom_particulars", "delivery_date", "custom_delivery_time"],
        as_dict=True,
    ) or {}

@frappe.whitelist()
def get_material_request_item_work_order_defaults(material_request, material_request_item):
    if not material_request or not material_request_item:
        return {}

    mr = frappe.get_doc("Material Request", material_request)
    mr.check_permission("read")

    row = next((item for item in mr.items if item.name == material_request_item), None)
    if not row:
        frappe.throw("Material Request Item row was not found.")

    default_wip_warehouse = frappe.db.get_single_value(
        "Manufacturing Settings", "default_wip_warehouse"
    )
    bom_filters = {"item": row.item_code, "is_default": 1, "docstatus": 1}
    fg_warehouse = row.warehouse
    if mr.material_request_type == "Manufacture" and mr.work_order:
        bom_filters.update(company=mr.company, is_active=1)
        branch = frappe.get_cached_doc("Branch", mr.custom_production_branch)
        default_wip_warehouse = branch.custom_workinprogress_warehouse or default_wip_warehouse
        fg_warehouse = branch.custom_target_warehouse or branch.custom_source_warehouse
    bom_no = frappe.db.get_value("BOM", bom_filters, "name")
    sales_order_customer = None
    if row.get("sales_order"):
        sales_order_customer = frappe.db.get_value("Sales Order", row.sales_order, "customer")

    schedule = frappe.db.get_value(
        "Sales Order Item", {"parent": row.sales_order, "name": row.sales_order_item},
        ["delivery_date", "custom_delivery_time"], as_dict=True,
    ) if row.sales_order_item else {}

    has_batch = bool(row.get("batch_no")) or bool(
        frappe.db.get_value("Item", row.item_code, "has_batch_no")
    )

    return {
        "company": mr.company,
        "transaction_date": mr.transaction_date,
        "material_request_type": mr.material_request_type,
        "item_code": row.item_code,
        "item_name": row.item_name,
        "qty": row.stock_qty - row.ordered_qty,
        "fg_warehouse": fg_warehouse,
        "wip_warehouse": default_wip_warehouse,
        "description": row.description,
        "stock_uom": row.stock_uom,
        "custom_delivery_date": (schedule or {}).get("delivery_date"),
        "custom_delivery_time": (schedule or {}).get("custom_delivery_time"),
        "expected_delivery_date": row.schedule_date,
        "sales_order": row.get("sales_order"),
        "sales_order_item": row.get("sales_order_item"),
        "bom_no": bom_no,
        "material_request": mr.name,
        "material_request_item": row.name,
        "project": row.project,
        "custom_customer": sales_order_customer,
        "custom_production_type": "Make to Order (Internal)" if has_batch else "Make to Stock",
    }
