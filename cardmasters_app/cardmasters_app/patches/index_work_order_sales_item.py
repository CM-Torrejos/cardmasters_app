import frappe


def execute():
    # Keep locking reads in production validation scoped to the affected order lines.
    frappe.db.add_index("Work Order", ["sales_order_item"])
