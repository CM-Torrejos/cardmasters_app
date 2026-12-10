from collections import Counter, defaultdict
from decimal import Decimal

import frappe
from frappe import _
from frappe.core.utils import html_to_plain_text


OPERATIONS = (
    "DIRECT TO FILM",
    "LARGE FORMAT PRINTING",
    "UV DIRECT TO FILM",
    "UV FLATBED",
    "UV ROLL TO ROLL",
    "UV STICKER PRINTING",
    "TARPAULIN PRINTING",
    "FOIL STAMP",
)


def batches(values):
    for start in range(0, len(values), 500):
        yield values[start:start + 500]


def execute(filters=None):
    columns = [
        {"fieldname": key, "label": label, "fieldtype": kind, "options": target, "width": width}
        for key, label, kind, target, width in (
            ("has_withdrawals", _("Entry"), "Data", None, 75),
            ("sales_order", _("Sales Order"), "Link", "Sales Order", 175),
            ("work_order", _("Work Order"), "Link", "Work Order", 175),
            ("workflow_state", _("Workflow State"), "Data", None, 150),
            ("item_name", _("Item Name"), "Data", None, 200),
            ("particulars", _("Particulars"), "Text", None, 300),
            ("withdrawals", _("Withdrawals"), "Text", None, 260),
            ("balay", _("Balay"), "Text", None, 135),
            ("operations", _("Operations"), "Data", None, 240),
        )
    ]
    selected = (filters or {}).get("operations") or []
    if isinstance(selected, str):
        selected = [selected]
    eligible = [operation for operation in OPERATIONS if not selected or operation in selected]
    if not eligible:
        return columns, []

    orders = frappe.get_list(
        "Work Order",
        filters=[["Work Order Operation", "operation", "in", eligible]],
        fields=["name as work_order", "sales_order", "workflow_state", "item_name",
                "custom_particulars as particulars"],
        distinct=True, order_by="\x60tabWork Order\x60.creation desc, \x60tabWork Order\x60.name asc",
        limit_page_length=0,
    )
    for group in batches(orders):
        names = [row.work_order for row in group]
        operations = defaultdict(list)
        for child in frappe.get_all(
            "Work Order Operation",
            filters={"parent": ["in", names], "parenttype": "Work Order", "parentfield": "operations"},
            fields=["parent", "operation"], order_by="parent, idx",
        ):
            if child.operation:
                operations[child.parent].append(child.operation)

        withdrawals = get_withdrawals(names, (filters or {}).get("withdrawal_user"))
        balays, single_order_balays = get_balays(names)
        for row in group:
            row_balays = balays[row.work_order]
            row.balay = "\n".join(row_balays)
            row.single_order_balays = [name for name in row_balays if name in single_order_balays]
            row.operations = ", ".join(operations[row.work_order])
            row.has_withdrawals = _("Yes") if row.work_order in withdrawals else _("No")
            row.withdrawals = "\n".join(withdrawals.get(row.work_order, []))
            if row.particulars and ("<" in row.particulars or "&" in row.particulars):
                row.particulars = html_to_plain_text(row.particulars)
    return columns, orders


def get_balays(work_orders):
    by_order = defaultdict(list)
    if not frappe.has_permission("Balay", "read"):
        return by_order, set()

    child_type = frappe.get_meta("Balay").get_field("work_orders").options
    links = frappe.get_all(
        child_type,
        filters={"parenttype": "Balay", "parentfield": "work_orders", "work_order": ["in", work_orders]},
        fields=["parent", "work_order"], distinct=True, order_by="parent asc, work_order asc",
    )
    single_order_balays = set()
    if links:
        visible = set(frappe.get_list(
            "Balay", filters={"name": ["in", sorted({link.parent for link in links})]},
            pluck="name", limit_page_length=0,
        ))
        # Count distinct work orders across the full Balay, including other report batches.
        if visible:
            members = frappe.get_all(
                child_type,
                filters={"parenttype": "Balay", "parentfield": "work_orders", "parent": ["in", sorted(visible)]},
                fields=["parent", "work_order"], distinct=True, order_by="parent, work_order",
            )
            counts = Counter(member.parent for member in members if member.work_order)
            single_order_balays = {name for name, count in counts.items() if count == 1}
        for link in links:
            if link.parent in visible:
                by_order[link.work_order].append(link.parent)
    return by_order, single_order_balays


def get_withdrawals(work_orders, user):
    filters = {"purpose": "Material Transfer for Manufacture", "docstatus": 1,
               "work_order": ["in", work_orders]}
    if user:
        filters["owner"] = user
    entries = frappe.get_list(
        "Stock Entry", filters=filters, fields=["name", "work_order"],
        order_by="posting_date, posting_time, name", limit_page_length=0,
    )
    withdrawals = defaultdict(list)
    for group in batches(entries):
        lines = defaultdict(list)
        for item in frappe.get_all(
            "Stock Entry Detail",
            filters={"parent": ["in", [entry.name for entry in group]],
                     "parenttype": "Stock Entry", "parentfield": "items"},
            fields=["parent", "item_name", "item_code", "qty", "uom"], order_by="parent, idx",
        ):
            qty = format(Decimal(str(item.qty)).normalize(), "f")
            lines[item.parent].append(f"• {item.item_name or item.item_code} ({qty} {item.uom})")
        for entry in group:
            withdrawals[entry.work_order].extend(lines[entry.name])
    return withdrawals
