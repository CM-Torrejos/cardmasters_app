import json

import frappe


def execute():
    old_field = "custom_manufacture_request"
    doctypes = ("Purchase Order Item", "Purchase Receipt Item")
    for dt in doctypes:
        if not frappe.db.exists("Custom Field", f"{dt}-{old_field}"):
            continue
        rows = frappe.get_all(dt, filters={old_field: ["is", "set"]},
                              fields=["name", "material_request", "material_request_item", old_field])
        for row in rows:
            source = row.get(old_field)
            if (row.material_request and row.material_request != source) or (
                row.material_request_item and frappe.db.get_value(
                    "Material Request Item", row.material_request_item, "parent"
                ) != source
            ):
                frappe.throw(f"Resolve the different Material Request references on {dt} {row.name} before migrating.")
            if not row.material_request:
                frappe.db.set_value(dt, row.name, "material_request", source, update_modified=False)

    for dt in doctypes:
        setter = f"{dt}-main-field_order"
        order = frappe.db.get_value("Property Setter", setter, "value")
        if order and old_field in json.loads(order):
            fields = [field for field in json.loads(order) if field != old_field]
            frappe.db.set_value("Property Setter", setter, "value", json.dumps(fields))
        frappe.delete_doc_if_exists("Custom Field", f"{dt}-{old_field}")
        frappe.clear_cache(doctype=dt)
