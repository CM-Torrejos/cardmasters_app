"""Sales confirms installation per line. Manufacturing controls when work can start."""

import frappe
from frappe import _
from frappe.utils import cint, now_datetime

NO = "No Installation"
PENDING = "For Installation"
ONGOING = "Ongoing Installation"
DONE = "Installed"
AUDIT_FIELDS = (
    "custom_installation_started_at", "custom_installation_started_by",
    "custom_installation_completed_at", "custom_installation_completed_by",
)


def validate_sales_order(doc, method=None):
    settings = frappe.get_cached_doc("Cardmasters Settings")
    candidates = set()
    if cint(settings.get("enable_installation_smart_prompt")):
        candidates = {item.item_code for item in settings.get("installation_candidate_items") or []}

    missing = []
    for row in doc.items:
        if not row.item_code or row.get("custom_installation") in (NO, PENDING):
            continue
        if row.get("custom_installation") or row.item_code in candidates:
            missing.append(str(row.idx))
        else:
            row.custom_installation = NO

    if missing:
        frappe.throw(
            _("Select For Installation or No Installation for Sales Order rows {0}.").format(
                ", ".join(missing)
            ),
            title=_("Installation Confirmation"),
        )


def has_manufacture_entry(work_order):
    return bool(frappe.db.exists("Stock Entry", {
        "work_order": work_order, "purpose": "Manufacture", "docstatus": 1,
    }))


def sync_manufacture_entry(doc, method=None):
    """Keep the list filter current even when one of several partial entries is cancelled."""
    if doc.purpose == "Manufacture" and doc.work_order:
        frappe.db.set_value(
            "Work Order", doc.work_order, "custom_has_manufacture_entry",
            int(has_manufacture_entry(doc.work_order)), update_modified=False,
        )


def backfill_manufacture_entries():
    # Custom Field fixtures are installed after patches.
    frappe.db.sql("""
        UPDATE `tabWork Order` wo
        LEFT JOIN (
            SELECT DISTINCT work_order FROM `tabStock Entry`
            WHERE purpose = 'Manufacture' AND docstatus = 1 AND work_order IS NOT NULL
        ) se ON se.work_order = wo.name
        SET wo.custom_has_manufacture_entry = (se.work_order IS NOT NULL)
        WHERE wo.custom_has_manufacture_entry IS NULL
           OR wo.custom_has_manufacture_entry != (se.work_order IS NOT NULL)
    """)


def validate_work_order(doc, method=None):
    previous = doc.get_doc_before_save()
    # Only inherit from the exact linked row. Two rows can have the same item code.
    if not previous or doc.has_value_changed("sales_order_item") or doc.has_value_changed("sales_order"):
        if doc.sales_order and doc.sales_order_item:
            doc.custom_installation = frappe.db.get_value(
                "Sales Order Item", {"parent": doc.sales_order, "name": doc.sales_order_item},
                "custom_installation",
            ) or NO
        elif not doc.get("custom_installation"):
            doc.custom_installation = NO

    for field in AUDIT_FIELDS:
        doc.set(field, previous.get(field) if previous else None)
    # Ignore posted values for this derived field, including stale open forms.
    doc.custom_has_manufacture_entry = int(bool(previous) and has_manufacture_entry(doc.name))
    old = previous.get("custom_installation") if previous else None
    new = doc.get("custom_installation")
    if new == old:
        return
    if old in (None, "", NO, PENDING) and new in (NO, PENDING):
        return
    if (old, new) not in ((PENDING, ONGOING), (ONGOING, DONE)):
        frappe.throw(_("Installation must progress from For Installation to Ongoing Installation to Installed."))
    if not doc.custom_has_manufacture_entry:
        frappe.throw(_("This Work Order needs a submitted Manufacture Stock Entry before installation can proceed."))

    if new == ONGOING:
        doc.custom_installation_started_at = now_datetime()
        doc.custom_installation_started_by = frappe.session.user
    else:
        doc.custom_installation_completed_at = now_datetime()
        doc.custom_installation_completed_by = frappe.session.user
