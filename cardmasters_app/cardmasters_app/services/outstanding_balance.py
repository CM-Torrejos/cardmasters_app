import frappe
from frappe import _
from frappe.utils import flt, fmt_money


MEMO_AMOUNT_FIELDS = ["sponsored_amount", "commercial_amount", "amount"]


def memo_amounts(grand_total, memo):
    sponsored = flt(memo.sponsored_amount)
    # Older Credit Memos stored the approved sponsorship in the hidden Amount field.
    if not sponsored and not flt(memo.commercial_amount) and flt(memo.amount) > 0:
        sponsored = flt(memo.amount)
    return {
        "sponsored_amount": sponsored,
        "commercial_amount": flt(flt(grand_total) - sponsored, 9),
    }


def validate_sponsorship_total(grand_total, amounts, currency):
    if amounts["commercial_amount"] < 0:
        frappe.throw(_(
            "The Sales Order grand total ({0}) is below the sponsored amount ({1}). "
            "This would make the commercial amount negative ({2}). "
            "Review the Sales Order items and Credit Memo sponsorship before trying again."
        ).format(*(fmt_money(value, currency=currency) for value in (
            grand_total, amounts["sponsored_amount"], amounts["commercial_amount"]
        ))), title=_("Negative Commercial Amount"))


def sync_linked_memo_amounts(order, method=None):
    for memo in frappe.db.get_values(
        "Credit Memo", filters={"sales_order": order.name, "docstatus": ["<", 2]},
        fieldname=["name", *MEMO_AMOUNT_FIELDS], as_dict=True, for_update=True,
    ):
        amounts = memo_amounts(order.grand_total, memo)
        changes = {field: value for field, value in amounts.items() if memo[field] != value}
        if changes:
            frappe.db.set_value("Credit Memo", memo.name, changes, update_modified=False)


def set_sales_order_amounts(order, method=None):
    memo = None
    if not order.is_new():
        memo = frappe.db.get_value(
            "Credit Memo", {"sales_order": order.name, "docstatus": 1}, MEMO_AMOUNT_FIELDS,
            as_dict=True,
        )
    if memo:
        amounts = memo_amounts(order.grand_total, memo)
        if method in ("validate", "before_update_after_submit"):
            validate_sponsorship_total(order.grand_total, amounts, order.currency)
        order.custom_commercial_amount = amounts["commercial_amount"]
    else:
        order.custom_commercial_amount = flt(order.grand_total)
    order.custom_outstanding_balance = calculate_outstanding(order)


def calculate_outstanding(order):
    if order.status == "Closed":
        return 0

    if order.is_new():
        return max(0, order.custom_commercial_amount - flt(order.advance_paid))

    return existing_order_outstanding(
        order.name, order.status, order.custom_commercial_amount, order.advance_paid
    )


def existing_order_outstanding(name, status, commercial_amount, advance_paid):
    if status == "Closed":
        return 0

    invoice_names = frappe.get_all(
        "Sales Invoice Item",
        filters={"sales_order": name, "docstatus": 1},
        pluck="parent",
        distinct=True,
    )
    paid_on_invoices = 0
    allocated_advances = 0
    if invoice_names:
        invoices = frappe.get_all(
            "Sales Invoice",
            filters={"name": ["in", invoice_names], "docstatus": 1},
            fields=["grand_total", "outstanding_amount"],
        )
        paid_on_invoices = sum(inv.grand_total - inv.outstanding_amount for inv in invoices)
        advances = frappe.get_all(
            "Sales Invoice Advance",
            filters={"parent": ["in", invoice_names], "docstatus": 1},
            pluck="allocated_amount",
        )
        allocated_advances = sum(advances)

    unallocated_advance = max(0, flt(advance_paid) - allocated_advances)
    return max(0, commercial_amount - paid_on_invoices - unallocated_advance)


def get_sales_order_outstanding(so_name):
    if not so_name:
        return 0
    order = frappe.get_doc("Sales Order", so_name)
    set_sales_order_amounts(order)
    return order.custom_outstanding_balance


def refresh_sales_order_amounts(so_name):
    order = frappe.get_doc("Sales Order", so_name, for_update=True)
    set_sales_order_amounts(order)
    frappe.db.set_value("Sales Order", so_name, {
        "custom_commercial_amount": order.custom_commercial_amount,
        "custom_outstanding_balance": order.custom_outstanding_balance,
    }, update_modified=False)


def update_so_balance_on_invoice(doc, method):
    for name in sorted({item.sales_order for item in doc.items if item.sales_order}):
        refresh_sales_order_amounts(name)


def update_so_balance_on_payment(doc, method):
    if doc.doctype == "Journal Entry":
        references = [(row.reference_type, row.reference_name) for row in doc.accounts]
    else:
        references = [(row.reference_doctype, row.reference_name) for row in doc.references]

    orders = {name for doctype, name in references if doctype == "Sales Order" and name}
    invoices = {name for doctype, name in references if doctype == "Sales Invoice" and name}
    if invoices:
        orders.update(frappe.get_all(
            "Sales Invoice Item",
            filters={"parent": ["in", sorted(invoices)], "sales_order": ["is", "set"]},
            pluck="sales_order",
        ))
    for name in sorted(orders):
        refresh_sales_order_amounts(name)
