import frappe
from frappe import _
from frappe.utils import nowdate
from frappe.model.workflow import apply_workflow, get_transitions

from cardmasters_app.cardmasters_app.doctype.cardmasters_settings.cardmasters_settings import (
    sales_order_workflow_automation_disabled,
)


def calculate_time_difference(doc, _method):
	"""
	Hooked into before_save of Artist Sheet.
	When workflow_state == 'Client Approved',
	set time_difference = expected_total_time - finished_total_time.
	Otherwise clear it.
	"""
	# ensure we have numeric values
	expected = doc.expected_total_time or 0
	actual   = doc.finished_total_time or 0

	if doc.workflow_state == "Client Approved":
		# assign difference
		doc.time_difference = expected - actual
	else:
		# reset (optional—drop this line if you want to preserve old values)
		doc.time_difference = None

def assign_artist_so(doc, _method):
	if not doc.sales_order:
		return

	# The Sales Order links to one Artist, so use the first populated row.
	artist = next((row.artist for row in doc.get("artists", []) if row.get("artist")), None)
	if artist:
		frappe.db.set_value("Sales Order", doc.sales_order, "custom_artist", artist)

def validate_submission(doc, _method):
	"""
	Prevent creating an Artist Card if its linked Sales Order or Material Request
	already has another Artist Card.
	"""
	for fieldname, label in (
		("sales_order", "Sales Order"),
		("material_request", "Material Request"),
	):
		linked_document = doc.get(fieldname)
		if not linked_document:
			continue

		existing_artist_card = frappe.db.exists(
			"Artist Card", {fieldname: linked_document}
		)
		if existing_artist_card:
			frappe.throw(
				_("{0} {1} already has an Artist Card ({2})").format(
					label, linked_document, existing_artist_card
				)
			)
			
def update_so_workflow_state(doc, _method):
	if sales_order_workflow_automation_disabled():
		return

	if not doc.sales_order:
		return

	so = frappe.get_doc("Sales Order", doc.sales_order)
	if (so.workflow_state and so.workflow_state == 'Pending'):
		so = apply_workflow(so, "Begin Layout")
		so.save()


def sync_sales_order_artist_fields(card, method=None):
	previous = card.get_doc_before_save()
	order_names = {card.sales_order, previous.sales_order if previous else None}
	for name in sorted(filter(None, order_names)):
		order = frappe.get_doc("Sales Order", name, for_update=True)
		if order.docstatus == 2 or not order.has_permission("write"):
			continue

		# A document-level write grant covers level zero. Higher levels can
		# have their own role grants, including grants limited to the owner.
		roles = frappe.get_roles()
		writable_levels = {0}
		writable_levels.update(
			perm.permlevel for perm in order.get_permissions()
			if perm.write and perm.role in roles
			and (not perm.if_owner or order.owner == frappe.session.user)
		)
		fields = [order.meta.get_field(key) for key in ("custom_artists", "custom_artist_card_status")]
		if not all(
			df and not df.read_only and (not order.docstatus or df.allow_on_submit)
			and (frappe.session.user == "Administrator" or df.permlevel in writable_levels)
			for df in fields
		):
			continue

		# Clear the former order when the card moves or loses its link.
		artists = [row.artist for row in card.artists if row.artist] if name == card.sales_order else []
		state = card.get("workflow_state") if name == card.sales_order else None
		if artists != [row.artist for row in order.custom_artists]:
			order.set("custom_artists", [{"artist": artist} for artist in artists])
			for row in order.custom_artists:
				row.docstatus = order.docstatus
			order.update_child_table("custom_artists")
		elif state == order.custom_artist_card_status:
			continue
		order.db_set("custom_artist_card_status", state, notify=True)
