"""Keep Sales Order workflows manual when automation is switched off."""

import frappe
from erpnext.selling.doctype.sales_order.sales_order import get_work_order_items
from frappe import _
from frappe.model.workflow import apply_workflow, get_workflow_name
from frappe.utils import cint

from cardmasters_app.cardmasters_app.doctype.cardmasters_settings.cardmasters_settings import (
    sales_order_workflow_automation_disabled,
)


def complete_production_without_work_orders(doc, method=None):
    """Set the final submitted state before Frappe creates workflow actions."""
    if doc._action != "submit" or sales_order_workflow_automation_disabled():
        return

    completed_state = frappe.db.get_single_value("Cardmasters Settings", "so_production_completed_status")
    workflow_name = get_workflow_name(doc.doctype) if completed_state else None
    if not workflow_name:
        return

    workflow = frappe.get_cached_doc("Workflow", workflow_name)
    state_field = workflow.workflow_state_field
    if doc.get(state_field) == completed_state or not any(
        row.state == completed_state and cint(row.doc_status) == 1 for row in workflow.states
    ):
        return

    if not doc.skip_delivery_note:
        candidates = [row for row in get_work_order_items(doc.name) if row["pending_qty"] > 0]
        if any(row["bom"] for row in candidates):
            return

        # The Work Order dialog can also use an active BOM selected manually.
        item_codes = list({row["item_code"] for row in candidates})
        if item_codes and frappe.db.exists(
            "BOM", {"item": ("in", item_codes), "is_active": 1, "docstatus": 1}
        ):
            return

    frappe.db.set_value(doc.doctype, doc.name, state_field, completed_state, update_modified=False)
    doc.set(state_field, completed_state)


def protect_sales_order_workflow(doc, method=None):
    if not sales_order_workflow_automation_disabled() or doc.is_new():
        return

    previous = doc.get_doc_before_save()
    workflow_name = get_workflow_name("Sales Order")
    if not previous or not workflow_name:
        return

    state_field = frappe.get_cached_doc("Workflow", workflow_name).workflow_state_field
    if previous.get(state_field) == doc.get(state_field):
        return
    if frappe.flags.get("manual_sales_order_workflow") == doc.name:
        return

    frappe.throw(_(
        "Automatic Sales Order workflow transitions are disabled in Cardmasters Settings. "
        "Use the Actions menu to change this Sales Order's workflow state."
    ))


@frappe.whitelist()
def apply_manual_workflow(doc, action):
    """Allow the standard Actions endpoint; retain Frappe's workflow checks."""
    data = frappe.parse_json(doc) if isinstance(doc, str) else doc
    if data.get("doctype") != "Sales Order":
        return apply_workflow(doc, action)

    previous = frappe.flags.get("manual_sales_order_workflow")
    frappe.flags.manual_sales_order_workflow = data.get("name")
    try:
        return apply_workflow(doc, action)
    finally:
        frappe.flags.manual_sales_order_workflow = previous
