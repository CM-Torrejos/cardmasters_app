from collections import defaultdict

import frappe


def _visible(doctype, filters, fields, or_filters=None):
    if not frappe.has_permission(doctype, "read"):
        return []
    return [
        doc for doc in frappe.get_list(
            doctype, filters={"docstatus": 1, **filters}, or_filters=or_filters,
            fields=["name", *fields], order_by="creation asc", limit_page_length=0,
        )
        if frappe.has_permission(doctype, "read", doc=doc.name)
    ]


@frappe.whitelist()
def get_procurement(source_type, source_name):
    if source_type not in ("Sales Order", "Work Order"):
        frappe.throw(frappe._("Select a Sales Order or Work Order."))
    source = frappe.get_doc(source_type, source_name)
    if not frappe.has_permission("Purchase Order", "read") or not frappe.has_permission(source_type, "read", doc=source):
        return None
    work_orders = [source.name]
    po_names = set()
    if source_type == "Sales Order":
        work_orders = [wo.name for wo in _visible(
            "Work Order", {"docstatus": ["!=", 2]}, ["custom_document", "custom_document_id", "sales_order"],
            [["sales_order", "=", source.name], ["custom_document_id", "=", source.name]],
        ) if wo.sales_order == source.name or wo.custom_document == "Sales Order"]
        links = [["sales_order", "=", source.name]]
        if source.items:
            links.append(["sales_order_item", "in", [row.name for row in source.items]])
        po_names.update(frappe.get_all(
            "Purchase Order Item", filters={"parenttype": "Purchase Order", "parentfield": "items", "docstatus": 1},
            or_filters=links, pluck="parent",
        ))

    po_links = []
    if work_orders:
        po_links.append(["custom_work_order", "in", work_orders])
        po_names.update(sco.purchase_order for sco in _visible(
            "Subcontracting Order", {"custom_work_order": ["in", work_orders]}, ["purchase_order"],
        ) if sco.purchase_order)
    if po_names:
        po_links.append(["name", "in", sorted(po_names)])
    if not po_links:
        return []
    orders = _visible("Purchase Order", {"is_subcontracted": 1},
                      ["supplier", "status", "schedule_date", "is_old_subcontracting_flow", "custom_work_order"], po_links)
    if not orders:
        return []
    # PO access alone does not grant access to the supplier directory.
    suppliers = {po.get("supplier") for po in orders if po.get("supplier")}
    readable = set()
    if suppliers and frappe.has_permission("Supplier", "read"):
        readable = {
            name for name in frappe.get_list("Supplier", filters={"name": ["in", sorted(suppliers)]},
                                            pluck="name", limit_page_length=0)
            if frappe.has_permission("Supplier", "read", doc=name)
        }
    for po in orders:
        if po.get("supplier") not in readable:
            po.pop("supplier", None)
    by_po = {po.name: po for po in orders}
    for po in orders:
        po.orders = []
    scos = _visible("Subcontracting Order", {"purchase_order": ["in", list(by_po)]},
                    ["purchase_order", "status", "schedule_date", "custom_work_order"])
    for sco in scos:
        by_po[sco.purchase_order].orders.append(sco)

    work_order_names = {doc.custom_work_order for doc in [*orders, *scos] if doc.custom_work_order}
    visible_work_orders = {
        wo.name: wo for wo in _visible(
            "Work Order", {"name": ["in", sorted(work_order_names)], "docstatus": ["!=", 2]},
            ["production_item", "qty", "stock_uom"],
        )
    } if work_order_names else {}
    for po in orders:
        parent = po.custom_work_order
        po.work_order = visible_work_orders.get(parent)
        if not po.work_order:
            po.pop("custom_work_order", None)
        for sco in po.orders:
            sco.work_order = visible_work_orders.get(sco.pop("custom_work_order", None) or parent)

    _attach_ordered_items(scos, "Subcontracting Order", "stock_uom")
    _attach_ordered_items([po for po in orders if not po.orders or po.is_old_subcontracting_flow],
                          "Purchase Order", "uom")
    _attach_activity(scos, "subcontracting_order", "Subcontracting Receipt")
    _attach_activity([po for po in orders if po.is_old_subcontracting_flow], "purchase_order", "Purchase Receipt")
    return orders


def _attach_ordered_items(orders, doctype, unit_field):
    if not orders:
        return
    by_name = {order.name: order for order in orders}
    for order in orders:
        order.ordered_items = []
    for row in frappe.get_all(
        doctype + " Item", filters={"parent": ["in", list(by_name)], "parenttype": doctype, "parentfield": "items"},
        fields=["parent", "item_code", "qty", unit_field], order_by="parent, idx",
    ):
        by_name[row.parent].ordered_items.append({"item_code": row.item_code, "qty": row.qty, "uom": row[unit_field]})


def _attach_activity(orders, link, receipt_type):
    if not orders:
        return
    by_name = {order.name: order for order in orders}
    for order in orders:
        order.transfers = []
        order.receipts = []

    transfers = _visible("Stock Entry", {link: ["in", list(by_name)]},
                         [link, "docstatus", "is_return", "posting_date"])
    by_transfer = {doc.name: doc for doc in transfers}
    for doc in transfers:
        doc.materials = []
        by_name[doc[link]].transfers.append(doc)
    if transfers:
        for row in frappe.get_all(
            "Stock Entry Detail", filters={"parent": ["in", list(by_transfer)], "parenttype": "Stock Entry"},
            fields=["parent", "item_code", "qty", "uom"], order_by="parent, idx",
        ):
            by_transfer[row.parent].materials.append(row)

    receipt_rows = frappe.get_all(
        receipt_type + " Item", filters={link: ["in", list(by_name)], "parenttype": receipt_type, "docstatus": 1},
        fields=["parent", link, "item_code", "qty", "stock_uom" if link == "subcontracting_order" else "uom"],
        order_by="parent, idx",
    )
    rows_by_parent = defaultdict(list)
    for row in receipt_rows:
        rows_by_parent[row.parent].append(row)
    if rows_by_parent:
        for doc in _visible(receipt_type, {"name": ["in", list(rows_by_parent)]}, ["status", "posting_date"]):
            materials = defaultdict(list)
            for row in rows_by_parent[doc.name]:
                materials[row[link]].append({"item_code": row.item_code, "qty": row.qty, "uom": row.uom or row.stock_uom})
            for name, items in materials.items():
                by_name[name].receipts.append({**doc, "materials": items})
