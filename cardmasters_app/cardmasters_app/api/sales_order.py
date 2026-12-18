import frappe
from frappe import _
from frappe.model.mapper import get_mapped_doc
import json

from cardmasters_app.cardmasters_app.services.delivery_schedule import sales_item_link
from cardmasters_app.cardmasters_app.services.particulars import prepare_particulars


@frappe.whitelist()
def get_sales_order_procurement_progress(sales_order_name: str, include_materials: bool = False):
    sales_order = frappe.get_doc("Sales Order", sales_order_name)
    # A readable Work Order can link to a restricted procurement source.
    if not frappe.has_permission("Sales Order", "read", doc=sales_order):
        return None
    return _procurement_progress(sales_order, include_materials)


def _procurement_progress(request, include_materials):
    is_sales_order = request.doctype == "Sales Order"
    reference = "sales_order" if is_sales_order else "material_request"
    item_codes = {row.item_code for row in request.items if row.item_code}
    if not item_codes:
        return {}

    procurement_items = set(frappe.get_all(
        "Item",
        filters={"name": ["in", sorted(item_codes)], "custom_procurement_service_item": 1},
        pluck="name",
    ))
    items_by_row = {row.name: row for row in request.items}
    can_read_orders = frappe.has_permission("Purchase Order", "read")
    can_read_receipts = frappe.has_permission("Purchase Receipt", "read")
    progress = {}

    def group(item_code, detail, stock_uom):
        source = items_by_row.get(detail)
        if source and source.item_code != item_code:
            source = None
        key = source.name if source else f"material:{item_code}"
        return progress.setdefault(key, {
            "item_code": item_code,
            "stock_uom": stock_uom,
            "source_row": {
                "idx": source.idx, "stock_qty": source.stock_qty,
                "custom_particulars": source.get("custom_particulars"),
            } if include_materials and source else None,
            "service_row": bool(source and item_code in procurement_items),
            "purchase_orders": [] if can_read_orders else None,
            "purchase_receipts": [] if can_read_receipts else None,
        })

    for row in request.items:
        if row.item_code in procurement_items:
            group(row.item_code, row.name, row.stock_uom)
    if not (can_read_orders or can_read_receipts) or (not progress and not include_materials):
        return progress

    detail_field = reference + "_item"
    source_links = [[detail_field, "in", list(items_by_row)]]
    if include_materials:
        source_links.append([reference, "=", request.name])
    link_fields = [reference, detail_field]
    linked_purchase_items = frappe.get_all(
        "Purchase Order Item",
        filters={"parenttype": "Purchase Order", "parentfield": "items", "docstatus": 1},
        or_filters=source_links,
        fields=["name", "parent", *link_fields, "item_code", "qty", "uom",
                "stock_qty", "stock_uom", "received_qty", "conversion_factor", "schedule_date"],
        order_by="parent asc, idx asc",
    )

    def belongs(row, detail):
        if not is_sales_order:
            return request.name == row.material_request
        if row.sales_order and row.sales_order != request.name:
            return False
        source = items_by_row.get(detail)
        exact = source and source.item_code == row.item_code
        return bool((exact and (include_materials or row.item_code in procurement_items))
                    or (include_materials and row.sales_order == request.name))

    purchase_items = {row.name: row for row in linked_purchase_items if belongs(row, row.get(detail_field))}
    purchase_orders = (
        _get_readable_procurement_documents("Purchase Order", purchase_items.values())
        if can_read_orders else {}
    )
    orders_by_item = {}
    for row in purchase_items.values():
        order = purchase_orders.get(row.parent)
        if not order:
            continue
        entry = {
            **order,
            "qty": row.qty,
            "uom": row.uom,
            "schedule_date": row.schedule_date,
            "stock_qty": row.stock_qty,
            "open_qty": max(0, row.qty - (row.received_qty or 0)) * (row.conversion_factor or 1)
                        if order.docstatus == 1 and order.status != "Closed" else 0,
            "receipts": [],
        }
        orders_by_item[row.name] = entry
        group(row.item_code, row.get(detail_field), row.stock_uom)["purchase_orders"].append(entry)

    if not can_read_receipts:
        return progress

    receipt_links = list(source_links)
    if purchase_items:
        receipt_links.append(["purchase_order_item", "in", list(purchase_items)])
    receipt_items = frappe.get_all(
        "Purchase Receipt Item",
        filters={"parenttype": "Purchase Receipt", "parentfield": "items", "docstatus": 1},
        or_filters=receipt_links,
        fields=[
            "parent", *link_fields, "purchase_order", "purchase_order_item",
            "item_code", "qty", "uom", "stock_uom", "stock_qty", "return_qty_from_rejected_warehouse",
        ],
        order_by="parent asc, idx asc",
    )
    receipts = _get_readable_procurement_documents("Purchase Receipt", receipt_items, "posting_date", "is_return")
    for row in receipt_items:
        receipt = receipts.get(row.parent)
        purchase_item = purchase_items.get(row.purchase_order_item)
        source_item = row.get(detail_field) or (purchase_item.get(detail_field) if purchase_item else None)
        inherited = purchase_item and purchase_item.item_code == row.item_code and not row.get(reference)
        if not receipt or not (belongs(row, source_item) or (include_materials and inherited)):
            continue

        # Rejected goods never entered accepted stock. Their return must not reduce it.
        rejected_return = receipt.is_return and row.return_qty_from_rejected_warehouse
        entry = {**receipt, "qty": 0 if rejected_return else row.qty, "uom": row.uom,
                 "stock_qty": 0 if rejected_return else row.stock_qty}
        order = orders_by_item.get(row.purchase_order_item)
        if order and purchase_item.get(detail_field) == source_item and purchase_item.item_code == row.item_code:
            order["receipts"].append(entry)
        else:
            entry["is_direct"] = not (row.purchase_order or row.purchase_order_item)
            group(row.item_code, source_item, row.stock_uom)["purchase_receipts"].append(entry)

    return progress


def _get_readable_procurement_documents(doctype, item_rows, *extra_fields):
    names = sorted({row.parent for row in item_rows})
    if not names:
        return {}
    return {
        doc.name: doc for doc in frappe.get_list(
            doctype,
            filters={"name": ["in", names], "docstatus": 1},
            fields=["name", "status", "docstatus", *extra_fields],
            limit_page_length=0,
        )
        if frappe.has_permission(doctype, "read", doc=doc.name)
    }


@frappe.whitelist()
def get_sales_order_batch_transit(sales_order_name):
    """Return FG transit and consignment balances without allocating shared stock to WOs.

    The existing endpoint and qty key continue to represent transit for older clients.
    """
    from erpnext.stock.doctype.serial_and_batch_bundle.serial_and_batch_bundle import get_auto_batch_nos
    from frappe.utils import flt, now_datetime

    sales_order = frappe.get_doc("Sales Order", sales_order_name)
    sales_order.check_permission("read")
    work_orders = frappe.get_list(
        "Work Order",
        filters={"docstatus": ["!=", 2]},
        or_filters={"sales_order": sales_order.name, "custom_document_id": sales_order.name},
        fields=["name", "custom_batch", "production_item"],
        limit_page_length=0,
    )
    batch_names = sorted({wo.custom_batch for wo in work_orders if wo.custom_batch})
    if not batch_names:
        return {}

    warehouse_types = {
        warehouse.name: warehouse.warehouse_type
        for warehouse in frappe.get_list(
            "Warehouse",
            filters={
                "company": sales_order.company,
                "warehouse_type": ["in", ["Transit", "Consignment"]],
                "is_group": 0,
            },
            fields=["name", "warehouse_type"],
            limit_page_length=0,
        )
    }
    if not warehouse_types:
        return {}

    batches = {
        batch.name: batch
        for batch in frappe.get_list(
            "Batch",
            filters={"name": ["in", batch_names]},
            fields=["name", "item", "stock_uom"],
            limit_page_length=0,
        )
    }
    if not batches:
        return {}

    # ERPNext combines direct batch ledger rows and Serial and Batch Bundles.
    # Physical stock still counts when expired or reserved.
    # get_batch_qty's HTTP argument validation only accepts one batch name.
    # Its underlying query supports lists and keeps this to one grouped lookup.
    holdings = get_auto_batch_nos(frappe._dict(
        batch_no=list(batches),
        warehouse=list(warehouse_types),
        company=sales_order.company,
        for_stock_levels=True,
        ignore_reserved_stock=True,
        posting_datetime=now_datetime(),
        do_not_check_future_batches=True,
    ))
    quantities = {}
    for holding in holdings or []:
        warehouse_type = warehouse_types.get(holding.warehouse)
        if warehouse_type and flt(holding.qty) > 0:
            batch_quantities = quantities.setdefault(holding.batch_no, {})
            batch_quantities[warehouse_type] = batch_quantities.get(warehouse_type, 0) + flt(holding.qty)

    return {
        wo.name: {
            "batch_no": wo.custom_batch,
            "qty": quantities[wo.custom_batch].get("Transit", 0),
            "consignment_qty": quantities[wo.custom_batch].get("Consignment", 0),
            "stock_uom": batches[wo.custom_batch].stock_uom,
        }
        for wo in work_orders
        if wo.custom_batch in quantities
        and wo.custom_batch in batches
        and batches[wo.custom_batch].item == wo.production_item
    }


@frappe.whitelist()
def get_current_user_employee_branch():
    """Return the branch from the Employee record linked to the current user."""
    if frappe.session.user in ("Administrator", "Guest"):
        return None

    return (
        frappe.db.get_value(
            "Employee",
            {
                "user_id": frappe.session.user,
                "status": "Active",
            },
            "branch",
        )
        or frappe.db.get_value("Employee", {"user_id": frappe.session.user}, "branch")
    )


@frappe.whitelist()
def make_batched_material_transfer(source_name, target_doc=None):
    """Prepare an unsaved Material Transfer from a submitted Sales Order."""
    def include_item(source):
        return bool(frappe.get_cached_value("Item", source.item_code, "is_stock_item"))

    def map_item(source, target, source_parent):
        target.qty = source.qty
        target.conversion_factor = source.conversion_factor or 1
        target.transfer_qty = target.qty * target.conversion_factor
        target.use_serial_batch_fields = 1

        if frappe.get_cached_value("Item", source.item_code, "has_batch_no"):
            from cardmasters_app.cardmasters_app.services.batch_handler import (
                get_batch_source_warehouse,
                resolve_sales_order_batch,
            )

            target.batch_no = resolve_sales_order_batch(
                source_parent.name,
                source.name,
                source.item_code,
            )
            target.s_warehouse = get_batch_source_warehouse(
                target.batch_no, target.transfer_qty, source_parent.company
            )

    def set_defaults(source, target):
        target.purpose = "Material Transfer"
        target.set_stock_entry_type()
        target.company = source.company
        target.custom_sales_order = source.name
        target.to_warehouse = None
        target.set_missing_values()

    stock_entry = get_mapped_doc(
        "Sales Order",
        source_name,
        {
            "Sales Order": {
                "doctype": "Stock Entry",
                "validation": {"docstatus": ["=", 1]},
            },
            "Sales Order Item": {
                "doctype": "Stock Entry Detail",
                "condition": include_item,
                "postprocess": map_item,
            },
        },
        target_doc,
        set_defaults,
    )

    if not stock_entry.items:
        frappe.throw(_("Sales Order {0} has no stock items to transfer.").format(source_name))

    return stock_entry

@frappe.whitelist()
def make_quotation_from_so(source_name):
    # Create the Quotation using the mapper
    target_doc = get_mapped_doc("Sales Order", source_name, {
        "Sales Order": {
            "doctype": "Quotation",
            "field_map": {
                "customer": "party_name",
                "customer_name": "customer_name",
                "name": "custom_sales_order_ref"
            }
        },
        "Sales Order Item": {
            "doctype": "Quotation Item",
        }
    })

    # Set mandatory Quotation fields
    target_doc.quotation_to = "Customer"
    
    return target_doc

@frappe.whitelist()
def create_project_for_sales_order(project_name, branch=None):
    """
    Creates a Project document server-side so that all before_insert/after_insert
    hooks on Project fire correctly. Returns the new Project name.
    """
    if not project_name:
        frappe.throw("Project name is required.")

    project = frappe.new_doc("Project")
    project.project_name = project_name

    if branch:
        project.custom_branch = branch

    project.insert()
    return project.name


@frappe.whitelist()
def update_custom_child_fields(
    parent_doctype, trans_items, parent_doctype_name, child_docname="items",
    new_project_name=None, new_customer=None, expected_customer=None,
    customer_details=None, expected_modified=None,
):
    from cardmasters_app.cardmasters_app.services.sales_order_updates import check_direct

    if parent_doctype == "Sales Order":
        order = check_direct(parent_doctype_name)
        if expected_modified and expected_modified != str(order.modified):
            frappe.throw(_("Sales Order changed. Reload and review the latest details."))
    return _apply_update(parent_doctype, trans_items, parent_doctype_name, child_docname,
                         new_project_name, new_customer, expected_customer, customer_details, expected_modified)


def _apply_update(
    parent_doctype, trans_items, parent_doctype_name, child_docname="items",
    new_project_name=None, new_customer=None, expected_customer=None,
    customer_details=None, expected_modified=None,
):
    from cardmasters_app.cardmasters_app.services.production_balance import _update_child_qty_rate as update_child_qty_rate
    # BULLETPROOFING: Frappe sometimes parses arrays automatically from the frontend.
    # The standard core function strictly expects a string. We ensure both forms exist.
    if isinstance(trans_items, list):
        data = trans_items
        trans_items_str = json.dumps(trans_items)
    else:
        data = json.loads(trans_items)
        trans_items_str = trans_items

    if new_customer or customer_details:
        from cardmasters_app.cardmasters_app.services.sales_order_customer import correct_customer

        if parent_doctype != "Sales Order" or child_docname != "items" or not expected_customer:
            frappe.throw(_("Invalid Sales Order customer correction."))
        correct_customer(parent_doctype_name, expected_customer, new_customer, customer_details, expected_modified)

    # STEP 1: Let standard ERPNext handle all Qty, Rate, Stock, and GL logic safely
    # (Pass the stringified version)
    update_child_qty_rate(parent_doctype, trans_items_str, parent_doctype_name, child_docname)

    # STEP 2: Setup table name
    child_table = f"{parent_doctype} Item"

    if parent_doctype == "Sales Order" and any(row.get("item_code") and not row.get("docname") for row in data):
        # ERPNext appends new rows in request order and assigns their names during insert.
        existing = {row.get("docname") for row in data}
        order = frappe.get_doc(parent_doctype, parent_doctype_name)
        added = [item for item in order.get(child_docname) if item.name not in existing]
        inputs = [row for row in data if row.get("item_code") and not row.get("docname")]
        for row, item in zip(inputs, added, strict=True):
            row["docname"] = item.name
            row.setdefault("custom_delivery_time", order.custom_delivery_time)

    # STEP 3: Save ONLY our custom fields directly to the database
    for row in data:
        if row.get("docname"):
            item = frappe.get_doc(child_table, row["docname"])
            if (item.parenttype, item.parent, item.parentfield) != (parent_doctype, parent_doctype_name, child_docname):
                frappe.throw(_("Item does not belong to this order."))
            values = {
                "custom_particulars": prepare_particulars(item, row.get("custom_particulars", item.custom_particulars)),
            }
            if parent_doctype == "Sales Order" and "custom_delivery_time" in row:
                values["custom_delivery_time"] = row["custom_delivery_time"] or None
            frappe.db.set_value(child_table, item.name, values, update_modified=False)
            
    # Keep the project link in the same transaction as the item and customer edits.
    if new_project_name and parent_doctype == "Sales Order":
        frappe.db.set_value("Sales Order", parent_doctype_name, "project", new_project_name)
    
    # STEP 5: Update the parent document's timestamp so the UI knows it was refreshed
    frappe.db.set_value(parent_doctype, parent_doctype_name, "modified", frappe.utils.now())

@frappe.whitelist()
def get_sales_order_html(sales_order_name):
    if not sales_order_name:
        return ""

    if not frappe.db.exists("Sales Order", sales_order_name):
        return ""

    try:
        print_format = get_default_print_format("Sales Order")

        html = frappe.get_print(
            doctype="Sales Order",
            name=sales_order_name,
            print_format=print_format,
            as_pdf=False,
        )
        return html
    except Exception as e:
        frappe.log_error(f"Error generating Sales Order HTML: {e}")
        return "<div>Error loading Sales Order</div>"

def get_default_print_format(doctype):
    meta = frappe.get_meta(doctype)

    if meta.default_print_format:
        return meta.default_print_format
    
    return meta.default_print_format or "Standard"

@frappe.whitelist()
def get_sales_order_outstanding(so_name):
    from cardmasters_app.cardmasters_app.services.outstanding_balance import get_sales_order_outstanding as get_outstanding
    return get_outstanding(so_name)


@frappe.whitelist()
def get_customer_sales_order_outstanding(customer, company):
    """Sum submitted Sales Order balances visible to the current user."""
    if not customer or not company:
        return 0

    sales_orders = frappe.get_list(
        "Sales Order",
        filters={
            "customer": customer,
            "company": company,
            "docstatus": 1,
            "custom_outstanding_balance": [">", 0],
        },
        fields=["custom_outstanding_balance"],
        limit_page_length=0,
    )

    return sum(sales_order.custom_outstanding_balance or 0 for sales_order in sales_orders)


@frappe.whitelist()
def get_customer_dashboard_balance(customer, company):
    """Return the same company balance shown in the Customer dashboard Stats section."""
    if not customer or not company:
        return None

    customer_doc = frappe.get_doc("Customer", customer)
    customer_doc.check_permission("read")

    from erpnext.accounts.party import get_dashboard_info

    # ERPNext returns None when the user cannot read the party's invoice DocType.
    dashboard_info = get_dashboard_info("Customer", customer, customer_doc.loyalty_program) or []
    return next((info for info in dashboard_info if info.get("company") == company), None)


@frappe.whitelist()
def get_deadline_sync_preview(sales_order: str):
    return _deadline_sync_preview(sales_order)


@frappe.whitelist(methods=["POST"])
def sync_deadlines(sales_order: str, preview: str | dict):
    from frappe.utils import escape_html

    current = _deadline_sync_preview(sales_order, for_update=True)
    if frappe.parse_json(preview) != current:
        frappe.throw(_("The delivery schedule or linked documents changed. Open Sync Deadlines again."))

    for row in current["documents"]:
        changes = {field: value for field, value in row["new"].items() if row["old"][field] != value}
        frappe.db.set_value(row["doctype"], row["name"], changes)
        frappe.get_doc(row["doctype"], row["name"]).add_comment(
            "Info",
            _("Delivery schedule synced from Sales Order {0}.").format(escape_html(sales_order)),
        )

    return len(current["documents"])


def _check_deadline_permissions(doc, old, new):
    doc.check_permission("read")
    if frappe.session.user == "Administrator":
        return

    roles = frappe.get_roles()
    rules = [
        rule for rule in doc.meta.permissions
        if rule.role in roles and (not rule.if_owner or doc.owner == frappe.session.user)
    ]
    for field, value in new.items():
        df = doc.meta.get_field(field)
        if not df.permlevel:
            if old[field] != value:
                doc.check_permission("write")
            continue

        # Preview displays both fields. Apply writes only the fields that changed.
        level_rules = [rule for rule in rules if rule.permlevel == df.permlevel]
        if not any(rule.read for rule in level_rules) or (
            old[field] != value and not any(rule.write for rule in level_rules)
        ):
            frappe.throw(
                _("Insufficient permission to sync {0} on {1} {2}.").format(_(df.label), _(doc.doctype), doc.name),
                frappe.PermissionError,
            )


def _deadline_sync_preview(sales_order, for_update=False):
    from frappe.utils import get_time, getdate

    order = frappe.get_doc("Sales Order", sales_order, for_update=for_update)
    order.check_permission("write")
    if order.docstatus == 2:
        frappe.throw(_("Sync Deadlines requires an active Sales Order."))

    items = {item.name: item for item in order.items}
    cards = frappe.db.get_values(
        "Artist Card", {"sales_order": order.name, "docstatus": ["<", 2]},
        ["name", "delivery_date", "delivery_time"], as_dict=True, order_by="name", for_update=for_update,
    )
    work_order = frappe.qb.DocType("Work Order")
    links = work_order.sales_order_item.isin(list(items)) | (
        (work_order.custom_document == "Sales Order") & work_order.custom_document_item_id.isin(list(items))
    )
    request_items = frappe.get_all(
        "Material Request Item", filters={"sales_order_item": ["in", list(items)]}, pluck="name"
    ) if items else []
    if request_items:
        links |= work_order.material_request_item.isin(request_items) | (
            (work_order.custom_document == "Material Request")
            & work_order.custom_document_item_id.isin(request_items)
        )
    query = (
        frappe.qb.from_(work_order)
        .select(work_order.name, work_order.sales_order, work_order.sales_order_item,
                work_order.custom_document, work_order.custom_document_id, work_order.custom_document_item_id,
                work_order.material_request_item, work_order.custom_delivery_date, work_order.custom_delivery_time)
        .where((work_order.docstatus < 2) & links)
        .orderby(work_order.name)
    )
    documents = []

    def add_change(doctype, name, old, new, item=None):
        if old != new:
            _check_deadline_permissions(frappe.get_doc(doctype, name), old, new)
            documents.append(dict(doctype=doctype, name=name, old=old, new=new, item=item))

    def schedule(date, time, prefix=""):
        return {
            f"{prefix}delivery_date": str(getdate(date)) if date else None,
            f"{prefix}delivery_time": str(get_time(time)) if time not in (None, "") else None,
        }

    # Artist Cards reference the whole Sales Order and have one delivery schedule.
    for card in cards:
        add_change("Artist Card", card.name, schedule(card.delivery_date, card.delivery_time),
                   schedule(order.delivery_date, order.custom_delivery_time))

    if items:
        for wo in (query.for_update() if for_update else query).run(as_dict=True):
            parent, detail = sales_item_link(wo)
            item = items.get(detail)
            if item and (not parent or parent == order.name):
                add_change("Work Order", wo.name, schedule(wo.custom_delivery_date, wo.custom_delivery_time, "custom_"),
                           schedule(item.delivery_date, item.custom_delivery_time, "custom_"), item.name)
    return {"documents": documents}
