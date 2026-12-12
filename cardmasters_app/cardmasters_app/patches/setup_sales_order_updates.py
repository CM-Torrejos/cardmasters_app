"""Migrate the known button restriction to server-enforced permissions once."""
import frappe


def execute():
    settings = frappe.get_doc("Cardmasters Settings")
    if settings.sales_order_approval_roles or settings.sales_order_request_roles:
        return
    roles = set(frappe.get_all("Role", filters={"disabled": 0}, pluck="name"))
    script = frappe.db.get_value("Client Script", "Hide Update Items", ["dt", "enabled", "script"], as_dict=True)
    approvers = ("CMv2 Sales Coordinator", "CMv2 WL Packaging and Labels")
    if script and script.enabled:
        import re

        match = re.search(r"allowed_roles\s*=\s*\[([^]]+)\]", script.script)
        if (script.dt != "Sales Order" or not match or
                set(re.findall(r"""["']([^"']+)["']""", match.group(1))) != set(approvers)):
            frappe.throw("Review the custom Hide Update Items script before migrating its permissions.")
    for role in approvers:
        if role in roles:
            settings.append("sales_order_approval_roles", {"role": role})
    for role in ("CM Office Sales", "CMv2 Office Sales", "CMv3 Office Sales", "CMv2 Field Sales"):
        if role in roles:
            settings.append("sales_order_request_roles", {"role": role})
    if not settings.sales_order_approval_roles:
        return
    settings.enable_sales_order_update_requests = int(bool(settings.sales_order_request_roles))
    settings.save(ignore_permissions=True)
    if script and script.enabled:
        frappe.db.set_value("Client Script", "Hide Update Items", "enabled", 0)
    frappe.clear_cache(doctype="Sales Order")
