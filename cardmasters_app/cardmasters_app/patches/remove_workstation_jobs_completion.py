import json

import frappe
from frappe.model import delete_fields


def execute():
    doctype = "Work Order Operation"
    fieldname = "custom_workstation_hidden"
    setter = "Work Order Operation-main-field_order"
    field_order = frappe.db.get_value("Property Setter", setter, "value")
    if field_order:
        fields = json.loads(field_order)
        if fieldname in fields:
            fields.remove(fieldname)
            frappe.db.set_value("Property Setter", setter, "value", json.dumps(fields))

    frappe.delete_doc_if_exists("Custom Field", f"{doctype}-{fieldname}")
    delete_fields({doctype: [fieldname]}, delete=True)
    frappe.clear_cache(doctype=doctype)
