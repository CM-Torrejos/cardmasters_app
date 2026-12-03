"""Track customer correction eligibility from Sales Order creation."""
import frappe
from frappe import _
from frappe.utils import escape_html
from frappe.utils.caching import request_cache

HISTORY_FIELD = "custom_customer_edit_history"
ELIGIBLE = "Eligible"
LOCK_MESSAGE = "Customer edit is permanently locked."


def sync_artist_customer(doc, method=None):
    if doc.sales_order:
        doc.customer = frappe.db.get_value("Sales Order", doc.sales_order, "customer", for_update=True)


@request_cache
def reference_fields(doctype):
    meta = frappe.get_meta(doctype)
    targets = {"Sales Order", "Sales Order Item", "Artist Card", "Batch"}
    direct = [(f.fieldname, f.options) for f in meta.get_link_fields() if f.options in targets]
    for field in ("so_detail", "sales_order_item", "custom_sales_order_item"):
        if meta.has_field(field) and meta.get_field(field).fieldtype == "Data":
            direct.append((field, "Sales Order Item"))
    dynamic = [(f.fieldname, f.options) for f in meta.get_dynamic_link_fields()]
    if doctype == "Work Order":
        dynamic.append(("custom_document_id", "custom_document"))
    return direct, dynamic


def linked_orders(doc):
    """Resolve direct and item links, and links through either allowed document."""
    refs = {target: set() for target in ("Sales Order", "Sales Order Item", "Artist Card", "Batch")}
    for row in [doc, *doc.get_all_children()]:
        direct, dynamic = reference_fields(row.doctype)
        for field, target in direct:
            if value := row.get(field):
                refs[target].add(value)
        for field, selector in dynamic:
            target = row.get(selector)
            if target in refs and (value := row.get(field)):
                refs[target].add(value)

    orders = refs["Sales Order"]
    if refs["Batch"]:
        batches = frappe.db.get_values(
            "Batch", {"name": ["in", sorted(refs["Batch"])]},
            ["custom_sales_order", "custom_sales_order_item", "reference_doctype", "reference_name"],
            as_dict=True,
        )
        for batch in batches:
            orders.add(batch.custom_sales_order)
            if batch.custom_sales_order_item:
                refs["Sales Order Item"].add(batch.custom_sales_order_item)
            if batch.reference_doctype == "Sales Order":
                orders.add(batch.reference_name)
    for target, field in (("Sales Order Item", "parent"), ("Artist Card", "sales_order")):
        if refs[target]:
            orders.update(frappe.db.get_values(target, {"name": ["in", sorted(refs[target])]}, field, pluck=True))
    orders.discard(None)
    orders.discard("")
    if doc.doctype == "Sales Order":
        orders.discard(doc.name)
    if doc.get("parenttype") == "Sales Order":
        orders.discard(doc.parent)
    return orders


def record_downstream_document(doc, method=None):
    # Desk activity (comments, assignments, versions, tags) is not business fulfillment.
    if doc.meta.module in ("Core", "Desk", "Custom", "Email", "Workflow", "Integrations", "Printing"):
        return
    if doc.doctype in ("Artist Card", "Batch"):
        return
    if not frappe.get_meta("Sales Order").has_field(HISTORY_FIELD):
        return  # During first installation, fixtures can still be pending.
    for name in sorted(linked_orders(doc)):
        state = frappe.db.get_value("Sales Order", name, [HISTORY_FIELD, "customer"], as_dict=True, for_update=True)
        if not state or state.get(HISTORY_FIELD) != ELIGIBLE:
            continue
        party = doc.get("customer")
        if doc.doctype == "Payment Entry" and doc.party_type == "Customer":
            party = doc.party
        if method != "on_trash" and party and doc.doctype in ("Payment Entry", "Delivery Note", "Sales Invoice") and party != state.customer:
            frappe.throw(_("Customer differs from Sales Order {0}. Reload the document.").format(name))
        frappe.db.set_value("Sales Order", name, HISTORY_FIELD, f"{doc.doctype} {doc.name}", update_modified=False)


@frappe.whitelist()
def customer_edit_status(sales_order: str):
    order = frappe.get_doc("Sales Order", sales_order)
    order.check_permission("read")
    return {"locked": order.get(HISTORY_FIELD) != ELIGIBLE, "customer": order.customer}


def correct_customer(name, expected_customer, new_customer):
    from erpnext.accounts.party import get_party_account_currency, get_party_details, validate_party_frozen_disabled

    order = frappe.get_doc("Sales Order", name, for_update=True)
    order.check_permission("write")
    order.check_permission("submit")
    if order.docstatus != 1 or order.get(HISTORY_FIELD) != ELIGIBLE:
        frappe.throw(_(LOCK_MESSAGE))
    if order.customer != expected_customer:
        frappe.throw(_("The Sales Order customer changed. Reload the order and try again."))
    if new_customer == order.customer:
        return

    details = get_party_details(
        party=new_customer, company=order.company, doctype=order.doctype,
        posting_date=order.transaction_date, currency=order.currency,
    )
    validate_party_frozen_disabled("Customer", new_customer)
    fields = {field: details.get(field) for field in (
        "customer_name", "customer_group", "territory", "customer_address", "address_display",
        "shipping_address_name", "shipping_address", "contact_person", "contact_display",
        "contact_phone", "contact_mobile", "contact_email", "language",
    ) if order.meta.has_field(field)}
    customer = frappe.get_doc("Customer", new_customer)
    for field in order.meta.fields:
        if (field.fetch_from or "").startswith("customer."):
            fields[field.fieldname] = customer.get(field.fetch_from.split(".", 1)[1])
    fields.update(customer=new_customer, party_account_currency=get_party_account_currency("Customer", new_customer, order.company))
    if order.title == order.customer_name:
        fields["title"] = customer.customer_name
    order.update(fields)
    order.check_permission("write")
    order.validate_proj_cust()
    order.validate_po()
    order.validate_currency()
    order.validate_party_address_and_contact()
    frappe.db.set_value("Sales Order", name, fields)
    order.check_credit_limit()
    message = _("Customer changed from {0} to {1} through Update Items.").format(
        escape_html(expected_customer), escape_html(new_customer)
    )
    order.add_comment("Info", message)
    for card in frappe.db.get_values("Artist Card", {"sales_order": name}, "name", pluck=True, for_update=True):
        frappe.db.set_value("Artist Card", card, "customer", new_customer)
        frappe.get_doc("Artist Card", card).add_comment("Info", message)
