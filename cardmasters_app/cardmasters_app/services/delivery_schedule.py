import frappe


def sales_item_link(work_order):
    """Return the source order and row for standard, backjob, and procurement Work Orders."""
    if work_order.sales_order_item:
        return work_order.sales_order, work_order.sales_order_item
    if work_order.custom_document == "Sales Order" and work_order.custom_document_item_id:
        return work_order.custom_document_id, work_order.custom_document_item_id
    request_item = work_order.material_request_item
    if not request_item and work_order.custom_document == "Material Request":
        request_item = work_order.custom_document_item_id
    if request_item:
        return frappe.db.get_value(
            "Material Request Item", request_item, ["sales_order", "sales_order_item"]
        ) or (None, None)
    return None, None


def set_work_order_delivery(doc, method=None):
    order, detail = sales_item_link(doc)
    if not detail:
        return
    filters = {"name": detail}
    if order:
        filters["parent"] = order
    schedule = frappe.db.get_value(
        "Sales Order Item", filters, ["delivery_date", "custom_delivery_time"]
    )
    if schedule:
        doc.custom_delivery_date, doc.custom_delivery_time = schedule


def default_item_delivery_times(doc, method=None):
    if doc.custom_delivery_time in (None, ""):
        return
    for item in doc.items:
        if item.custom_delivery_time in (None, ""):
            item.custom_delivery_time = doc.custom_delivery_time
