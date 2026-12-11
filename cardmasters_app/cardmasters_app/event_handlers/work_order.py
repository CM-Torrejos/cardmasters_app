import frappe
from frappe.model.workflow import apply_workflow  # get_transitions no longer used
from frappe import _
from frappe.utils import cint

from cardmasters_app.cardmasters_app.doctype.cardmasters_settings.cardmasters_settings import (
    sales_order_workflow_automation_disabled,
)


def complete_operations_on_workflow_transition(doc, method=None):
    """Complete operation progress when a submitted WO enters the configured state."""
    if doc.docstatus != 1:
        return

    previous = doc.get_doc_before_save()
    if not previous or previous.get("workflow_state") == doc.get("workflow_state"):
        return

    if not cint(frappe.db.get_single_value(
        "Cardmasters Settings", "auto_complete_operations_on_pending_consumption"
    )):
        return

    target_state = frappe.db.get_single_value(
        "Cardmasters Settings", "complete_operations_workflow_state"
    )
    if not target_state or doc.get("workflow_state") != target_state:
        return

    for row in doc.get("operations") or []:
        row.custom_progress = "Done"


def start_production_from_operation_progress(doc, method=None):
    """Advance a submitted, unstarted WO when an operation's progress changes.

    Run before update-after-submit so normal workflow validation, persistence,
    and version tracking handle the transition together with the operation edit.
    """
    if doc.docstatus != 1 or doc.get("workflow_state") != "Not Started":
        return

    previous = doc.get_doc_before_save()
    if not previous:
        return

    old_progress = {
        row.name: row.get("custom_progress")
        for row in previous.get("operations") or []
    }
    for row in doc.get("operations") or []:
        progress = row.get("custom_progress")
        if progress and progress not in ("Not Started", "On Hold"):
            if progress != old_progress.get(row.name):
                doc.workflow_state = "In Production"
                return

def revert_production_to_not_started(doc, method=None):
    """Revert a submitted WO when every operation is explicitly reset.

    Run before update-after-submit so Frappe validates the workflow transition
    and saves it together with the operation edits.
    """
    if doc.docstatus != 1 or doc.get("workflow_state") != "In Production":
        return

    previous = doc.get_doc_before_save()
    if not previous:
        return

    operations = doc.get("operations") or []
    if not operations or any(
        row.get("custom_progress") != "Not Started" for row in operations
    ):
        return

    old_progress = {
        row.name: row.get("custom_progress")
        for row in previous.get("operations") or []
    }
    # An unrelated save must not undo a manually started Work Order.
    if any(
        row.name in old_progress
        and old_progress[row.name] != row.get("custom_progress")
        for row in operations
    ):
        doc.workflow_state = "Not Started"

def pull_sales_order_details(doc, method=None):
	"""Runs on Work Order (e.g., validate/before_save).
	Copies header + line-level fields from Sales Order when linked,
	but gracefully skips when there's no SO.
	"""

	# --- No Sales Order? Skip politely and exit.
	if not doc.sales_order:
		frappe.msgprint("No Sales Order linked; skipping field inheritance.",
						alert=True, indicator="orange")
		return

	# --- Sales Order name provided but missing in DB
	if not frappe.db.exists("Sales Order", doc.sales_order):
		frappe.msgprint(f"Sales Order {doc.sales_order} not found; skipping field inheritance.",
						alert=True, indicator="orange")
		return

	# --- Load Sales Order and copy header fields
	so = frappe.get_doc("Sales Order", doc.sales_order)

	# --- Matches the Work Order Item to its Respective Sales Order Row
	so_item_row = None
	if getattr(doc, "sales_order_item", None):
		try:
			so_item_row = frappe.get_doc("Sales Order Item", doc.sales_order_item)
		except frappe.DoesNotExistError:
			for row in so.items:
				if row.name == doc.sales_order_item:
					so_item_row = row
					break

	# --- Fallback if the previous method failed to match
	if not so_item_row and doc.production_item:
		for row in so.items:
			if row.item_code == doc.production_item:
				so_item_row = row
				break

	# --- Pulls and sets the matched item row's specifics and particulars
	if so_item_row:

		so_item_specifics = so_item_row.get("custom_item_specifics")
		so_item_particulars = so_item_row.get("custom_particulars")
		so_has_advance_withdrawal = so_item_row.get("custom_has_advance_withdrawal")

		doc.custom_has_advance_withdrawal = so_has_advance_withdrawal

		# Checks if theres item specifics to pull
		if not so_item_specifics:
			doc.custom_item_specifics = ""
		else:
			doc.custom_item_specifics = so_item_specifics

		# Checks if theres item particulars to pull
		if not so_item_particulars:
			doc.custom_particulars = ""
		else:
			doc.custom_particulars = so_item_particulars

	else:
		hint = (f"SO Item not matched. Checked sales_order_item={getattr(doc, 'sales_order_item', None)} "
				f"and production_item={getattr(doc, 'production_item', None)}.")
		frappe.msgprint(f"Could not copy item-level specifics/particulars. {hint}",
						alert=True, indicator="orange")
	
	# --- Pull and sets header values
	doc.custom_customer = so.get("customer")
	doc.custom_for_new_flow = so.get("custom_for_new_flow")
	doc.custom_blue_order = so.get("custom_blue_order")
	doc.custom_rush_order = so.get("custom_rush_order")
	doc.custom_for_branch = so.get("custom_for_branch")

	# --- Pull and sets remarks
	so_remarks = so.get("custom_remarks")
	so_remarks_production = so.get("custom_remarks_production")

	if not so_remarks:
		doc.custom_remarks = "No Remarks from Customer"
	else:
		doc.custom_remarks = so_remarks

	if not so_remarks_production:
		doc.custom_remarks_production = "No Remarks for Production"
	else:
		doc.custom_remarks_production = so_remarks_production


_ARTIST_CARD_SOURCES = {"Sales Order": "sales_order", "Material Request": "material_request"}


def _artist_card_source(order):
	field = _ARTIST_CARD_SOURCES.get(order.get("custom_document"))
	if field and order.get("custom_document_id"):
		return field, order.custom_document_id
	for field in ("material_request", "sales_order"):
		if order.get(field):
			return field, order.get(field)
	return None, None


def _artist_card_fields(card):
	return {
		"custom_artist_card": card.name if card else None,
		"custom_artist_bom": (card.get("bom") or "No BOM from Artist") if card else None,
		"custom_artist_remarks": (card.get("remarks") or "No Remarks from Artist") if card else None,
	}


def _artist_rows(card):
	return [{"artist": row.artist} for row in card.artists if row.artist] if card else []


def _find_artist_card(field, name):
	if field:
		card_name = frappe.db.get_value("Artist Card", {field: name, "docstatus": ["<", 2]}, "name")
		if card_name:
			return frappe.get_doc("Artist Card", card_name)


def sync_artist_card_to_work_orders(card, method=None):
	# Include the previous link so moving a card also refreshes its former orders.
	filters = [["custom_artist_card", "=", card.name]]
	for field in _ARTIST_CARD_SOURCES.values():
		if card.get(field):
			filters.extend([[field, "=", card.get(field)], ["custom_document_id", "=", card.get(field)]])

	names = frappe.get_all("Work Order", filters={"docstatus": ["<", 2]},
		or_filters=filters, pluck="name", order_by="name")
	for name in names:
		order = frappe.get_doc("Work Order", name, for_update=True)
		if order.docstatus == 2:
			continue
		field, source_name = _artist_card_source(order)
		if field and card.get(field) == source_name:
			current = card
		elif order.custom_artist_card == card.name:
			current = _find_artist_card(field, source_name)
		else:
			continue

		fields = _artist_card_fields(current)
		rows = _artist_rows(current)
		artists_changed = [r.artist for r in order.custom_artists_assigned] != [r["artist"] for r in rows]
		if not artists_changed and all(order.get(key) == value for key, value in fields.items()):
			continue
		if artists_changed:
			order.set("custom_artists_assigned", rows)
			for row in order.custom_artists_assigned:
				row.docstatus = order.docstatus
			order.update_child_table("custom_artists_assigned")
		order.db_set(fields, notify=True)


def copy_artist_card_details(doc, method=None):
	source_field, source_name = _artist_card_source(doc)
	card = _find_artist_card(source_field, source_name)
	if card:
		doc.update(_artist_card_fields(card))
		doc.set("custom_artists_assigned", _artist_rows(card))
	elif source_field == "sales_order":
		frappe.publish_realtime(
			"msgprint",
			{
				"message": "This Work Order has no Artist Card. Be warned!",
				"title": "Warning",
				"indicator": "orange",
				"alert": True
			},
			user=frappe.session.user,
			after_commit=True
		)

def sales_order_state_transition(doc, method):
	if sales_order_workflow_automation_disabled():
		return

	# check if work order's sales order field is not empty
	if not doc.sales_order:
		return

	so_name = doc.sales_order

	# check if work order's sales order value exist in db 
	if not frappe.db.exists("Sales Order", so_name):
		frappe.msgprint(
			f"Sales Order {so_name} not found; skipping workflow transition.", 
			alert=True,
			indicator="orange"
		)
		return

	so = frappe.get_doc("Sales Order", so_name)
	artist_workflow_state = frappe.db.get_single_value(
		'Cardmasters Settings',
		'so_layout_workflow_state'
	)
	no_artist_workflow_state = frappe.db.get_single_value(
		'Cardmasters Settings',
		'so_no_layout_workflow_state'
	)
	prod_workflow_action = frappe.db.get_single_value(
		'Cardmasters Settings',
		'so_transition_to_production_workflow_action'
	)

	if not artist_workflow_state or not no_artist_workflow_state or not prod_workflow_action:
		frappe.msgprint(
			indicator="red",
			title="Sales Order's Workflow Transition Skipped",
			msg="Cardmasters Settings for Sales Order Workflow are missing. Please contact IT to configure them."
		)
		return

	if so.workflow_state in [artist_workflow_state, no_artist_workflow_state]:
		try:
			apply_workflow(so, prod_workflow_action)
		except Exception:
			frappe.log_error(
				frappe.get_traceback(),
				f"Failed to advance Sales Order workflow for {so.name}"
			)
			frappe.throw(
				indicator="red",
				title="Error",
				msg="Could not advance Sales Order workflow. Check state/permissions."
			)

def validate_so_workflow_state(doc, method):
    # Only check if there is a linked Sales Order
    if doc.sales_order:
        # Fetch the workflow state from the Sales Order
        so_workflow_state = frappe.db.get_value("Sales Order", doc.sales_order, "workflow_state")

        if so_workflow_state == "Pending":
            frappe.throw(
                _("Work Order cannot be created. Sales Order {0} is still in 'Pending' state.")
                .format(frappe.bold(doc.sales_order))
            )
			
def clear_child_rows(doc, method):
	# Clean up child table rows for this Work Order as needed.
	frappe.db.delete("Artist BOM table", {"parent": doc.name})

def work_order_workflow_trigger(doc, method):
    if sales_order_workflow_automation_disabled():
        return

    if method == "on_cancel" and getattr(doc.flags, "legacy_work_order_cleanup", False):
        return

    from frappe.model.workflow import apply_workflow, WorkflowTransitionError, get_transitions
    if not doc.sales_order:
        return

    # 1. Fetch Sales Order
    so = frappe.get_doc("Sales Order", doc.sales_order)
    
    # Structure: { row_id: required_qty }
    so_item_requirements = {item.name: item.qty for item in so.items if item.bom_no}

    if not so_item_requirements:
        return

    # 2. Fetch all linked Work Orders (Exclude cancelled)
    linked_wos = frappe.get_all("Work Order", 
        filters={"sales_order": so.name, "docstatus": ["<", 2]},
        fields=["sales_order_item", "workflow_state", "qty", "name"]
    )

    # 3. Calculate Total "Finished" Quantity per SO Row
    target_states = ["In Claiming", "Pending Claiming", "Pending Consumption"]
    row_qty_done_map = {row_id: 0 for row_id in so_item_requirements.keys()}

    for wo in linked_wos:
        if wo.name == doc.name:
            continue # Skip DB version of current doc
            
        if wo.workflow_state in target_states:
            if wo.sales_order_item in row_qty_done_map:
                row_qty_done_map[wo.sales_order_item] += wo.qty

    # Add current doc progress if it's not being cancelled
    if doc.docstatus < 2 and doc.workflow_state in target_states:
        if doc.sales_order_item in row_qty_done_map:
            row_qty_done_map[doc.sales_order_item] += doc.qty

    # 4. Evaluation Logic
    total_rows = len(so_item_requirements)
    fully_done_rows = 0
    any_qty_progress = False

    for row_id, req_qty in so_item_requirements.items():
        actual_qty = row_qty_done_map.get(row_id, 0)
        if actual_qty >= req_qty:
            fully_done_rows += 1
        if actual_qty > 0:
            any_qty_progress = True

    # 5. Determine Action
    action = None
    curr_so_state = so.workflow_state.strip() # Clean state name

    # Condition A: Everything is finished
    if fully_done_rows == total_rows:
        if curr_so_state != "Production Concluded":
            action = "Conclude Production"

    # Condition B: Partial Progress (Some qty done, or some rows done, but not all)
    elif any_qty_progress or fully_done_rows > 0:
        if curr_so_state == "Production":
            action = "Partially Conclude Production"
        elif curr_so_state == "Production Concluded":
            action = "Convert to Partial Production Concluded"

    # Condition C: Zero Progress (Everything reverted or cancelled)
    else:
        if curr_so_state in ["Partial Production Concluded", "Production Concluded"]:
            action = "Revert to Production"

    # 6. Apply Workflow
    if action:
        try:
            allowed_actions = [t.action for t in get_transitions(so)]
            if action in allowed_actions:
                apply_workflow(so, action)
            else:
                # Diagnostics: If it gets "stuck", this log will tell us exactly why
                frappe.log_error(
                    title="SO Workflow Logic Skip",
                    message=(f"Action: {action} | "
                             f"Current SO State: {curr_so_state} | "
                             f"Allowed: {allowed_actions} | "
                             f"Progress: {any_qty_progress} | "
                             f"Done Rows: {fully_done_rows}/{total_rows}")
                )
        except WorkflowTransitionError:
             frappe.log_error(title="SO Workflow Failure", message=f"Workflow error on {so.name}")
