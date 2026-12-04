import frappe
from frappe.model.workflow import get_transitions, get_workflow, has_approval_access
from frappe.utils import cint


@frappe.whitelist(methods=["POST"])
def requires_cancel_confirmation(doctype: str, docnames: str | list[str], action: str) -> bool:
    workflow = get_workflow(doctype)
    cancelled = {state.state for state in workflow.states if cint(state.doc_status) == 2}

    for name in frappe.parse_json(docnames):
        doc = frappe.get_doc(doctype, name)
        doc.check_permission("read")
        if not doc.docstatus.is_submitted():
            continue

        transitions = get_transitions(doc, workflow)
        transition = next((row for row in reversed(transitions) if row.action == action), None)
        if (
            transition
            and transition.next_state in cancelled
            and has_approval_access(frappe.session.user, doc, transition)
        ):
            return True

    return False
