import frappe
from frappe import _

from cardmasters_app.cardmasters_app.services.production_balance import (
    ARCHIVED, load_balances, matches, normalize,
)


def review(item, wo, include_values=False):
    result = frappe._dict(work_order=wo.name, sales_order=wo.sales_order, status=wo.status,
                          item_code=wo.production_item, row_number=item.idx if item else None,
                          changes=[], issue="")
    if not matches(item, wo):
        result.issue = _("Check item link or stock unit")
        return result
    if normalize(item.custom_particulars) != normalize(wo.custom_particulars):
        result.particulars_conflict = True
        result.issue = _("Particulars")
        if include_values:
            result.changes.append(dict(label=result.issue, sales=item.custom_particulars or "",
                                       production=wo.custom_particulars or ""))
    return result


@frappe.whitelist()
def get_review(sales_order, work_order=None):
    order = frappe.get_doc("Sales Order", sales_order)
    order.check_permission("read")
    if order.docstatus != 1:
        return {}
    items = {i.name: i for i in order.items}
    comparisons = []
    if frappe.has_permission("Work Order", "read"):
        filters = {"sales_order": order.name, "docstatus": ["<", 2], "status": ["not in", ARCHIVED]}
        if work_order:
            filters["name"] = work_order
        for wo in frappe.get_list("Work Order", filters=filters, limit_page_length=0,
                                  fields=["name", "status", "sales_order", "sales_order_item",
                                          "production_item", "stock_uom", "product_bundle_item",
                                          "custom_production_type", "custom_particulars"]):
            if wo.custom_production_type != "Backjob":
                comparisons.append(review(items.get(wo.sales_order_item), wo, True))
    notice = None
    if work_order and comparisons:
        from cardmasters_app.cardmasters_app.services.sales_order_updates import changes, pending
        import json

        request = pending(order.name)
        if request:
            row = frappe.db.get_value("Work Order", work_order, "sales_order_item")
            original, proposed = json.loads(request.original), json.loads(request.proposal)
            fields = changes(original, proposed).get(row)
            if fields:
                old = next(i for i in original["rows"] if i["docname"] == row)
                new = next((i for i in proposed["rows"] if i.get("docname") == row), {})
                notice = dict(user=request.requested_by, changes=[
                    dict(field=k, before=old.get(k), after=new.get(k)) for k in fields
                ])
    return dict(pending=notice, comparisons=comparisons, balances={} if work_order else
                {k: b.summary() for k, b in load_balances(order.items).items()})


@frappe.whitelist(methods=["POST"])
def sync_particulars(work_order: str, modified: str):
    wo = frappe.get_doc("Work Order", work_order, for_update=True)
    wo.check_permission("write")
    if str(wo.modified) != modified:
        frappe.throw(_("Work Order changed. Reload before syncing particulars."))
    if (wo.docstatus == 2 or wo.status in ARCHIVED or wo.custom_production_type == "Backjob"
            or not wo.sales_order or not wo.sales_order_item):
        frappe.throw(_("This Work Order cannot sync particulars."))

    order = frappe.get_doc("Sales Order", wo.sales_order, for_update=True)
    order.check_permission("read")
    item = next((row for row in order.items if row.name == wo.sales_order_item), None)
    if order.docstatus != 1 or not matches(item, wo):
        frappe.throw(_("Check the linked Sales Order item and stock unit before syncing."))
    if not review(item, wo).particulars_conflict:
        return False

    wo.db_set("custom_particulars", item.custom_particulars, notify=True)
    message = _("Synced Particulars from Sales Order {0}, row {1}.").format(order.name, item.idx)
    wo.add_comment("Info", text=f'<span class="cm-work-order-update">{message}</span>')
    return True
