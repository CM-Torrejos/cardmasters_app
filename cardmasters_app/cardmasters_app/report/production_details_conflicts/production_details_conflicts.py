import frappe
from frappe import _

from cardmasters_app.cardmasters_app.api.production_review import review
from cardmasters_app.cardmasters_app.services.production_balance import ARCHIVED


def execute(filters=None):
    filters = frappe._dict(filters or {})
    columns = [
        dict(fieldname="sales_order", label=_("Sales Order"), fieldtype="Link", options="Sales Order", width=160),
        dict(fieldname="row_number", label=_("Row"), fieldtype="Int", width=60),
        dict(fieldname="work_order", label=_("Work Order"), fieldtype="Link", options="Work Order", width=190),
        dict(fieldname="status", label=_("Status"), fieldtype="Data", width=130),
        dict(fieldname="item_code", label=_("Item"), fieldtype="Link", options="Item", width=190),
        dict(fieldname="issue", label=_("Review"), fieldtype="Data", width=280),
    ]
    for doctype in ("Sales Order", "Work Order"):
        if not frappe.has_permission(doctype, "read"):
            frappe.throw(_("Read access to both orders is required."), frappe.PermissionError)
    excluded = list(ARCHIVED)
    if not frappe.utils.cint(filters.include_completed):
        excluded.append("Completed")
    conditions = {"docstatus": ["<", 2], "status": ["not in", excluded], "sales_order": ["is", "set"]}
    if filters.sales_order:
        conditions["sales_order"] = filters.sales_order
    work_orders = frappe.get_list("Work Order", filters=conditions, limit_page_length=0,
                                  fields=["name", "status", "sales_order", "sales_order_item",
                                          "production_item", "stock_uom", "product_bundle_item",
                                          "custom_production_type", "custom_particulars"])
    # Restrict both sides independently before reading their child rows.
    parents = list({w.sales_order for w in work_orders})
    allowed = set()
    for start in range(0, len(parents), 500):
        allowed.update(frappe.get_list("Sales Order", pluck="name", limit_page_length=0,
                                       filters={"docstatus": 1, "name": ["in", parents[start:start + 500]]}))
    visible = [w for w in work_orders if w.sales_order in allowed and w.custom_production_type != "Backjob"]
    items = {}
    for start in range(0, len(visible), 500):
        batch = visible[start:start + 500]
        names = [w.sales_order_item for w in batch if w.sales_order_item]
        if names:
            rows = frappe.get_all("Sales Order Item", filters={"name": ["in", names], "parent": ["in", list({w.sales_order for w in batch})]},
                                  fields=["name", "idx", "parent", "item_code", "stock_uom", "custom_particulars"])
            items.update({i.name: i for i in rows})
    data = []
    for wo in visible:
        row = review(items.get(wo.sales_order_item), wo)
        if row.issue:
            row.pop("changes")
            data.append(row)
    return columns, data
