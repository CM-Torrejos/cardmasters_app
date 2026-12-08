"""Preserve Balay documents, allocations and Stock Entry links during the rename."""

import json

import frappe
from frappe.model.utils.rename_field import update_property_setters, update_reports, update_users_report_view_settings


DOCTYPES = (("Withdrawal", "Balay"), ("Withdrawal Work Order", "Balay Work Order"))
FIELDS = (
	("Balay", "planned_withdrawal_qty", "planned_balay_qty"),
	("Balay Work Order", "withdrawal_qty", "balay_qty"),
	("Stock Entry", "custom_withdrawal", "custom_balay"),
	("Stock Entry", "custom_withdrawal_component", "custom_balay_component"),
)


def execute():
	# Check for ambiguous targets before the first MariaDB DDL (which commits).
	current_types = {}
	for old, new in DOCTYPES:
		if frappe.db.get_value("DocType", old, "module") == "Cardmasters App":
			if frappe.db.exists("DocType", new) or frappe.db.table_exists(new):
				frappe.throw(f"Both {old} and {new} exist. Reconcile them before migrating.")
			current_types[new] = old

	link_target = frappe.db.get_value("Custom Field", {"dt": "Stock Entry", "fieldname": "custom_withdrawal"}, "options")
	if link_target and link_target not in ("Withdrawal", "Balay"):
		frappe.throw("Stock Entry.custom_withdrawal links to a different document. Reconcile it before migrating.")
	if link_target == "Withdrawal" and "Balay" not in current_types and frappe.db.exists("DocType", "Withdrawal"):
		frappe.throw("Stock Entry.custom_withdrawal links to another app’s Withdrawal DocType. Review it before migrating.")

	for doctype, old, new in FIELDS:
		current = current_types.get(doctype, doctype)
		if frappe.db.table_exists(current):
			columns = {row[0] for row in frappe.db.describe(current)}
			if old in columns and new in columns:
				frappe.throw(f"Both {old} and {new} exist on {current}. Reconcile them before migrating.")

	for old, new in DOCTYPES:
		if new in current_types:
			frappe.rename_doc("DocType", old, new, force=True, rebuild_search=False)

	for doctype, old, new in FIELDS:
		if not frappe.db.table_exists(doctype):
			continue
		if old in {row[0] for row in frappe.db.describe(doctype)}:
			frappe.db.rename_column(doctype, old, new)

		if doctype == "Stock Entry":
			old_id = f"{doctype}-{old}"
			if frappe.db.exists("Custom Field", old_id):
				values = {"fieldname": new}
				if new == "custom_balay":
					values.update(label="Balay", options="Balay")
				else:
					values.update(label="Balay Component", insert_after="custom_balay", depends_on="eval:doc.custom_balay")
				frappe.db.set_value("Custom Field", old_id, values)
				frappe.rename_doc("Custom Field", old_id, f"{doctype}-{new}", force=True, rebuild_search=False)

		update_property_setters(doctype, old, new)
		update_reports(doctype, old, new)
		update_users_report_view_settings(doctype, old, new)
		for setter in frappe.get_all("Property Setter", filters={"doc_type": doctype, "property": "field_order"},
			fields=["name", "value"]):
			order = json.loads(setter.value or "[]")
			if old in order:
				frappe.db.set_value("Property Setter", setter.name, "value",
					json.dumps([new if field == old else field for field in order]))
		frappe.clear_cache(doctype=doctype)
