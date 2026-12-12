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
    return dict(comparisons=comparisons, balances={} if work_order else
                {k: b.summary() for k, b in load_balances(order.items).items()})
