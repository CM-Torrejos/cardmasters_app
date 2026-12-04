import json

import frappe


def execute():
    fieldname = "custom_sponsor_reason"
    setters = frappe.get_all(
        "Property Setter",
        filters={"doc_type": "Sales Order", "property": "field_order"},
        fields=["name", "value"],
    )
    for setter in setters:
        field_order = json.loads(setter.value or "[]")
        if fieldname in field_order:
            field_order.remove(fieldname)
            frappe.db.set_value("Property Setter", setter.name, "value", json.dumps(field_order))

    frappe.delete_doc_if_exists("Custom Field", f"Sales Order-{fieldname}")
    frappe.clear_cache(doctype="Sales Order")

    # On a fresh install the custom fields may still be waiting for fixture sync.
    columns = frappe.db.get_table_columns("Sales Order")
    if {"custom_payment_method", "custom_sponsored"}.issubset(columns):
        order = frappe.qb.DocType("Sales Order")
        (
            frappe.qb.update(order)
            .set(order.custom_sponsored, 1)
            .where(order.docstatus < 2)
            .where(order.custom_payment_method == "Credit Memo")
            .where(order.custom_sponsored.isnull() | (order.custom_sponsored == 0))
        ).run()
