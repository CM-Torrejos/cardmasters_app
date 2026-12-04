import json
import frappe
from frappe import _
from frappe.utils import flt

from cardmasters_app.cardmasters_app.doctype.cardmasters_settings.cardmasters_settings import (
    sales_order_workflow_automation_disabled,
)


def mark_credit_memo_as_sponsored(doc, _method=None):
	if doc.get("custom_payment_method") == "Credit Memo":
		doc.custom_sponsored = 1


def get_grant_covered_amount(grant_doc, sales_order_total):
	"""Return the portion of a Sales Order that the grant can still cover."""
	available_balance = flt(grant_doc.available_balance)

	if available_balance <= 0:
		frappe.throw(
			_("Grant {0} has no value left.").format(grant_doc.name)
		)

	return min(flt(sales_order_total), available_balance)


def set_branch_from_creator_employee(doc, _method=None):
	"""
	Fill the Sales Order branch from the Employee linked to the user
	creating the document. This also handles "impersonate user" flows by
	preferring the active session user over the draft document owner.
	"""
	if not doc.is_new():
		return

	if not doc.meta.has_field("branch") or doc.get("branch"):
		return

	users = [frappe.session.user, doc.owner]
	for user in users:
		if not user or user in ("Administrator", "Guest"):
			continue

		employee_branch = frappe.db.get_value(
			"Employee",
			{
				"user_id": user,
				"status": "Active",
			},
			"branch",
		)

		if not employee_branch:
			employee_branch = frappe.db.get_value("Employee", {"user_id": user}, "branch")

		if employee_branch:
			doc.set("branch", employee_branch)
			return


def sync_item_branches_with_header(doc, _method=None):
	if not doc.meta.has_field("branch") or not doc.get("branch"):
		return

	corrected = 0
	for item in doc.get("items", []):
		if item.meta.has_field("branch") and item.get("branch") != doc.branch:
			item.branch = doc.branch
			corrected += 1

	if corrected:
		frappe.msgprint(
			_("Difference between Branch and Line Item Branch found. This has been corrected."),
			alert=True,
			indicator="orange",
		)


def manage_grant_usage(doc, method):
	if not doc.custom_grant:
		return

	# Fetch the Grant Document
	grant_doc = frappe.get_doc("Grant", doc.custom_grant)

	# Security: Customer Match
	if grant_doc.customer != doc.customer:
		frappe.throw(_("Grant {0} belongs to {1}, not {2}")
					 .format(doc.custom_grant, grant_doc.customer, doc.customer))

	if method == "on_submit":
		covered_amount = get_grant_covered_amount(grant_doc, doc.grand_total)

		# Record only the amount covered by the grant. A Sales Order may be
		# worth more than the remaining grant balance.
		grant_doc.append("grant_entries", {
			"sales_order": doc.name,
			"transaction_date": doc.transaction_date,
			"grand_total": covered_amount,
			"created_by": frappe.session.user
		})
		
		# This triggers Grant.validate() which handles redeemed_value and available_balance
		grant_doc.save(ignore_permissions=True)

	elif method == "on_cancel":
		found = False
		for row in grant_doc.get("grant_entries")[:]:
			if row.sales_order == doc.name:
				grant_doc.get("grant_entries").remove(row)
				found = True
		
		if found:
			# Again, saving triggers the recalculation automatically
			grant_doc.save(ignore_permissions=True)

def manage_grant_update_on_submitted_doc(doc, method):
	# Only care if the document is already submitted
	if doc.docstatus != 1:
		return
		
	# Check what the database held BEFORE this save event
	db_values = frappe.db.get_value("Sales Order", doc.name, ["custom_grant"], as_dict=True)
	old_grant = db_values.custom_grant if db_values else None
	new_grant = doc.custom_grant

	# Case 1: Grant was added retroactively
	if not old_grant and new_grant:
		grant_doc = frappe.get_doc("Grant", new_grant)

		if grant_doc.customer != doc.customer:
			frappe.throw(_("Grant {0} belongs to {1}, not {2}")
						 .format(new_grant, grant_doc.customer, doc.customer))

		covered_amount = get_grant_covered_amount(grant_doc, doc.grand_total)

		grant_doc.append("grant_entries", {
			"sales_order": doc.name,
			"transaction_date": doc.transaction_date,
			"grand_total": covered_amount,
			"created_by": frappe.session.user
		})
		grant_doc.save(ignore_permissions=True)
		frappe.msgprint(_("Grant {0} ledger updated retroactively.").format(new_grant))

	# Case 2: Grant was removed retroactively
	elif old_grant and not new_grant:
		grant_doc = frappe.get_doc("Grant", old_grant)
		for row in grant_doc.get("grant_entries")[:]:
			if row.sales_order == doc.name:
				grant_doc.get("grant_entries").remove(row)
		grant_doc.save(ignore_permissions=True)
		frappe.msgprint(_("Ledger entry removed from Grant {0}.").format(old_grant))

# Customer must have an alias if its facebook
def validate_alias_on_facebook_channel(doc, _method):
	has_alias = frappe.db.get_value("Sales Channel", doc.custom_sales_channel, "has_alias")
	if has_alias == 1:
		customer = frappe.db.get_value("Customer", doc.customer, "custom_alias")
		if not customer:
			frappe.throw(("The selected Sales Channel requires you to input the Customer's alias in the Customer Masters"))

def check_artist_status(doc, _method):
	if sales_order_workflow_automation_disabled():
		return

	from frappe.model.workflow import apply_workflow
	# doc IS the Sales Order — no need to re-fetch it
	if doc.custom_artist:
		apply_workflow(doc, "Begin Layout")
		doc.save(ignore_permissions=True)


def update_item_class_on_update(doc, _method=None):
	"""
	PURPOSE: update the sales-order-item's class field to the item's default selling cost center
	when using the 'Update Items' button or manual row edits.
	"""
	# Look up the Company from the Parent Sales Order (DocType: Sales Order)
	order_company = frappe.db.get_value("Sales Order", doc.parent, "company")

	if order_company:
		# Check if the Item Master has a specific default for this Company
		item_specific_default = frappe.db.get_value("Item Default", 
			{
				"parent": doc.item_code, 
				"company": order_company
			}, 
			"selling_cost_center"
		)

		# Override the Cost Center if a specific default is found
		if item_specific_default:
			doc.cost_center = item_specific_default


def update_item_class_on_creation_from_quotation(doc, _method=None):
	"""
	PURPOSE: update the sales-order-item's class field to the item's 
	default selling cost center when a Sales Order is generated from a Quotation.
	"""
	if not doc.items:
		return

	for item in doc.items:
		# Search the 'Item Default' table using the Item Code and SO Company
		item_specific_default = frappe.db.get_value("Item Default", 
			{
				"parent": item.item_code, 
				"company": doc.company
			}, 
			"selling_cost_center"
		)

		# Force the Item-specific default into the mapped row
		if item_specific_default:
			item.cost_center = item_specific_default

def update_work_order_so_status(doc, method=None):
	"""
	Triggers on Sales Order update. 
	Finds all linked Work Orders and updates their sales order status.
	"""
	# Only proceed if the Sales Order has a workflow state
	if not doc.workflow_state:
		return

	# Find all Work Orders linked to this Sales Order
	work_orders = frappe.get_all("Work Order", 
		filters={"sales_order": doc.name}, 
		fields=["name", "custom_sales_order_state"]
	)

	for wo in work_orders:
		# Only update if the value has actually changed
		if wo.custom_sales_order_state != doc.workflow_state:
			frappe.db.set_value("Work Order", wo.name, "custom_sales_order_state", doc.workflow_state)

def strip_item_specifics_particulars_spaces(doc, method):
	"""
	Strips leading and trailing spaces from custom_item_specifics 
	in Sales Order Items before submission.
	"""
	for item in doc.items:
		if item.custom_item_specifics:
			item.custom_item_specifics = str(item.custom_item_specifics).strip()
		
		if item.custom_particulars:
			item.custom_particulars = str(item.custom_particulars).strip()

def validate_item_rates(doc, method=None):
	"""
	Keep Sales Order Item price-list values aligned with the final item rate.

	During a normal save, changing the document is enough because validation runs
	before persistence. ``on_update_after_submit`` runs after the submitted Sales
	Order has already been written, so those child rows must also be updated
	directly in the database.
	"""
	from frappe.utils import flt

	for item in doc.items:
		rate = flt(item.rate)
		values = {
			"price_list_rate": rate,
			"base_price_list_rate": flt(item.base_rate),
			"discount_percentage": 0,
			"discount_amount": 0,
			"margin_type": "",
			"margin_rate_or_amount": 0,
			"rate_with_margin": 0,
		}

		for fieldname, value in values.items():
			item.set(fieldname, value)

		if doc.docstatus == 1 and item.name:
			frappe.db.set_value(
				"Sales Order Item",
				item.name,
				values,
				update_modified=False,
			)

@frappe.whitelist()
def make_work_orders(items: str, sales_order: str, company: str, project: str | None = None):
	"""Make Work Orders against the given Sales Order for the given `items`"""
	frappe.has_permission("Sales Order", "read", sales_order, throw=True)

	items = json.loads(items).get("items")
	out = []

	custom_production_branch = frappe.db.get_value("Sales Order", sales_order, "custom_production_branch")

	for i in items:
		if not i.get("bom"):
			frappe.throw(_("Please select BOM against item {0}").format(i.get("item_code")))
		if not i.get("pending_qty"):
			frappe.throw(_("Please select Qty against item {0}").format(i.get("item_code")))

		work_order = frappe.get_doc(
			dict(
				doctype="Work Order",
				production_item=i["item_code"],
				bom_no=i.get("bom"),
				qty=i["pending_qty"],
				company=company,
				sales_order=sales_order,
				sales_order_item=i["sales_order_item"],
				project=project,
				fg_warehouse=i["warehouse"],
				description=i["description"],
				custom_production_branch=custom_production_branch
			)
		).insert()
		work_order.set_work_order_operations()
		work_order.flags.ignore_mandatory = True
		work_order.save()
		out.append(work_order)

	return [p.name for p in out]