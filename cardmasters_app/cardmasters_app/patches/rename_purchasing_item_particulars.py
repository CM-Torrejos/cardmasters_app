import json
import re

import frappe
from frappe.model.utils.rename_field import update_property_setters


OLD = "custom_item_specifics"
NEW = "custom_particulars"
ITEM_TABLES = ("Purchase Order Item", "Purchase Receipt Item", "Purchase Invoice Item")


def execute():
	# Check all three before DDL, which commits immediately on MariaDB.
	for dt in ITEM_TABLES:
		columns = {row[0] for row in frappe.db.describe(dt)}
		if OLD in columns and NEW in columns:
			frappe.throw(f"Both {OLD} and {NEW} exist on {dt}. Reconcile their values before migrating.")

	for dt in ITEM_TABLES:
		if OLD in {row[0] for row in frappe.db.describe(dt)}:
			frappe.db.rename_column(dt, OLD, NEW)

		old_name = f"{dt}-{OLD}"
		if frappe.db.exists("Custom Field", old_name):
			frappe.db.set_value("Custom Field", old_name, {"fieldname": NEW, "label": "Particulars"})
			frappe.rename_doc("Custom Field", old_name, f"{dt}-{NEW}", force=True)

		update_property_setters(dt, OLD, NEW)
		setter = f"{dt}-main-field_order"
		value = frappe.db.get_value("Property Setter", setter, "value")
		if value and OLD in value:
			order = [NEW if field == OLD else field for field in json.loads(value)]
			frappe.db.set_value("Property Setter", setter, "value", json.dumps(order))

		update_reports(dt)
		frappe.clear_cache(doctype=dt)
		frappe.clear_cache(doctype=dt.removesuffix(" Item"))

	# This site template prints the purchasing row directly.
	html = frappe.db.get_value(
		"Print Format", {"name": "Purchase Order", "doc_type": "Purchase Order"}, "html"
	)
	if html and "row." + OLD in html:
		updated_html = re.sub(r"\brow\." + OLD + r"\b", "row." + NEW, html)
		frappe.db.set_value("Print Format", "Purchase Order", "html", updated_html)
		frappe.clear_document_cache("Print Format", "Purchase Order")


def update_reports(dt):
	# Report Builder stores field/doctype pairs and qualified column-width keys.
	quoted_dt = re.escape(json.dumps(dt))
	reports = frappe.get_all(
		"Report",
		filters={
			"ref_doctype": dt.removesuffix(" Item"),
			"report_type": "Report Builder",
			"json": ["like", f"%{OLD}%"],
		},
		fields=["name", "json"],
	)
	for report in reports:
		value = re.sub(rf'"{OLD}"(\s*,\s*{quoted_dt})', rf'"{NEW}"\1', report.json)
		value = re.sub(rf'({quoted_dt}\s*,\s*)"{OLD}"', rf'\1"{NEW}"', value)
		value = value.replace(f'"{dt}:{OLD}"', f'"{dt}:{NEW}"')
		if value != report.json:
			frappe.db.set_value("Report", report.name, "json", value)
			frappe.clear_document_cache("Report", report.name)
