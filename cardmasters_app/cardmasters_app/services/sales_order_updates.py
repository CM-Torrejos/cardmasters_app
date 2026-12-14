"""Submitted Sales Order proposals. Lock the order before its single pending request."""
import json
import math
from datetime import time

import frappe
from frappe import _
from frappe.utils import cint, flt, getdate, now

from cardmasters_app.cardmasters_app.services.production_balance import load_balances, validate_change
from cardmasters_app.cardmasters_app.services.sales_order_customer import (
    CUSTOMER_DETAIL_LINKS, ELIGIBLE, HISTORY_FIELD, LOCK_MESSAGE,
)

REQUEST = "Sales Order Update Request"
ROW_FIELDS = ("item_code", "qty", "rate", "uom", "conversion_factor", "delivery_date",
              "custom_delivery_time", "custom_particulars")
HEADER = ("customer", *CUSTOMER_DETAIL_LINKS)


def access(order):
    settings = frappe.get_cached_doc("Cardmasters Settings")
    roles = set(frappe.get_roles())
    allowed = frappe.session.user == "Administrator" or any(
        r.role in roles for r in settings.get("sales_order_approval_roles") or [])
    approve = bool(allowed and order.has_permission("write"))
    enabled = bool(cint(settings.get("enable_sales_order_update_requests")))
    request = enabled and not allowed and any(r.role in roles for r in settings.get("sales_order_request_roles") or [])
    return frappe._dict(approve=approve, request=request, enabled=enabled)


def get_order(name, lock=False):
    order = frappe.get_doc("Sales Order", name, for_update=lock)
    order.check_permission("read")
    if order.docstatus != 1:
        frappe.throw(_("Only submitted Sales Orders can be updated."))
    return order


def pending(name, lock=False):
    key = frappe.db.get_value(REQUEST, {"pending_key": name, "status": "Pending"}, for_update=lock)
    return frappe.get_doc(REQUEST, key, for_update=lock) if key else None


def deny():
    frappe.throw(_("You do not have permission for this Sales Order update."), frappe.PermissionError)


def check_direct(name):
    order = get_order(name, True)
    if not access(order).approve:
        deny()
    if pending(name, True):
        frappe.throw(_("Review or reject the pending request before making a direct update."))
    return order


def snapshot(order):
    result = {k: order.get(k) or None for k in HEADER}
    result["rows"] = [
        dict({k: item.get(k) for k in ROW_FIELDS}, docname=item.name)
        for item in order.items
    ]
    for row in result["rows"]:
        if row["custom_delivery_time"] is not None:
            row["custom_delivery_time"] = str(row["custom_delivery_time"]).split(".")[0].zfill(8)
    return json.loads(frappe.as_json(result))


def changes(before, after):
    """A removed row affects its old WO. A new row has no WO yet."""
    rows = {r["docname"]: r for r in after["rows"] if r.get("docname")}
    result = {}
    for old in before["rows"]:
        key = old["docname"]
        row = rows.get(key)
        fields = ["removed"] if not row else [
            k for k in ROW_FIELDS if old[k] != row[k] and (old[k] or row[k])]
        if fields:
            result[key] = fields
    return result


def parse_row(data, original, idx):
    if not isinstance(data, dict):
        frappe.throw(_("Invalid item row."))
    row = {k: data.get(k) for k in ROW_FIELDS}
    row["docname"] = original.name if original else None
    for key in ("item_code", "uom", "delivery_date"):
        if not isinstance(row[key], str) or not row[key].strip():
            frappe.throw(_("Item, UOM and delivery date are required on row {0}.").format(idx))
    for key in ("custom_particulars", "custom_delivery_time"):
        if row[key] is not None and not isinstance(row[key], str):
            frappe.throw(_("Invalid text or time on row {0}.").format(idx))
    for key in ("qty", "conversion_factor", "rate"):
        try:
            n = float(row[key])
        except (TypeError, ValueError, OverflowError):
            n = math.nan
        if not math.isfinite(n) or n < 0 or (key != "rate" and n == 0):
            frappe.throw(_("Check quantity, conversion and rate on row {0}.").format(idx))
        row[key] = n
    row["delivery_date"] = str(getdate(row["delivery_date"]))
    if row["custom_delivery_time"]:
        try:
            raw = row["custom_delivery_time"]
            value = time.fromisoformat(raw.zfill(8) if len(raw) == 7 else raw)
            if value.tzinfo is not None:
                raise ValueError
            row["custom_delivery_time"] = value.isoformat(timespec="seconds")
        except ValueError:
            frappe.throw(_("Invalid delivery time on row {0}.").format(idx))
    else:
        row["custom_delivery_time"] = None
    if row["custom_particulars"] and (not original or row["custom_particulars"] != original.custom_particulars):
        from frappe.utils.html_utils import sanitize_html
        row["custom_particulars"] = sanitize_html(row["custom_particulars"], linkify=True)
    if not original or original.item_code != row["item_code"]:
        item = frappe.db.get_value("Item", row["item_code"], ["disabled", "is_sales_item"], as_dict=True)
        if not item or item.disabled or not item.is_sales_item:
            frappe.throw(_("Choose an active sales item for row {0}.").format(idx))
    if (not original or original.item_code != row["item_code"] or original.uom != row["uom"]
            or original.qty != row["qty"] or flt(original.conversion_factor) != row["conversion_factor"]):
        uom = frappe.db.get_value("UOM", row["uom"], ["enabled", "must_be_whole_number"], as_dict=True)
        if not uom or not uom.enabled or (uom.must_be_whole_number and not row["qty"].is_integer()):
            frappe.throw(_("Check UOM and quantity on row {0}.").format(idx))
    return row


def validate(order, proposal):
    payload = frappe.parse_json(proposal)
    if not isinstance(payload, dict) or not isinstance(payload.get("rows"), list) or not payload["rows"]:
        frappe.throw(_("At least one Sales Order item is required."))
    before = snapshot(order)
    result = {key: payload.get(key, before[key]) or None for key in HEADER}
    if not result["customer"] or any(v and not isinstance(v, str) for v in result.values()):
        frappe.throw(_("Invalid customer details."))
    if any(result[k] != before[k] for k in HEADER):
        if order.get(HISTORY_FIELD) != ELIGIBLE:
            frappe.throw(_(LOCK_MESSAGE))
        customer = frappe.get_doc("Customer", result["customer"])
        customer.check_permission("read")
        if customer.disabled:
            frappe.throw(_("Select an active customer."))
        # Only validate the proposed links in memory. No customer or order writes.
        try:
            order.update(result)
            order.validate_party_address_and_contact()
        finally:
            order.update({k: before[k] for k in HEADER})
    items = {i.name: i for i in order.items}
    remaining = items.copy()
    result["rows"] = []
    for idx, data in enumerate(payload["rows"], 1):
        key = data.get("docname") if isinstance(data, dict) else None
        if key and (not isinstance(key, str) or key not in remaining):
            frappe.throw(_("Duplicate or unknown Sales Order row. Reload and retry."))
        original = remaining.pop(key) if key else None
        result["rows"].append(parse_row(data, original, idx))

    balances = load_balances(order.items, lock=True)
    proposed = {r["docname"]: r for r in result["rows"] if r["docname"]}
    for key, item in items.items():
        row = proposed.get(key)
        replaced = not row or row["item_code"] != item.item_code
        stock = 0 if replaced else row["qty"] * row["conversion_factor"]
        validate_change(item, balances[key], stock, replaced)
        if replaced:
            from erpnext.controllers.accounts_controller import validate_child_on_delete
            validate_child_on_delete(item, order)
        elif row["qty"] < flt(item.delivered_qty) or flt(row["qty"] * row["rate"], 6) < flt(item.billed_amt, 6):
            if row["qty"] != item.qty or row["rate"] != item.rate:
                frappe.throw(_("Row {0} would fall below delivered quantity or billed amount.").format(item.idx))
    if (not changes(before, result) and not any(not r["docname"] for r in result["rows"])
            and all(before[k] == result[k] for k in HEADER)):
        frappe.throw(_("Make at least one change before sending an update request."))
    return result


def public_request(doc, full=False):
    record = {k: str(doc.get(k) or "") for k in (
        "name", "status", "requested_by", "creation", "modified", "reason", "reviewed_by", "reviewed_on", "remarks")}
    if full:
        for k in ("original", "proposal", "approved", "revisions"):
            record[k] = json.loads(doc.get(k)) if doc.get(k) else None
    return record


@frappe.whitelist()
def context(sales_order: str):
    order = get_order(sales_order)
    doc = pending(order.name)
    data = public_request(doc, True) if doc else None
    if data:
        customer_locked = order.get(HISTORY_FIELD) != ELIGIBLE and any(
            data["original"][key] != data["proposal"][key] for key in HEADER)
        data["stale"] = customer_locked or snapshot(order) != data["original"]
    return dict(access=access(order), pending=data, modified=str(order.modified),
                history=frappe.db.count(REQUEST, {"sales_order": order.name}),
                balances={key: b.summary() for key, b in load_balances(order.items).items()})


@frappe.whitelist()
def history(sales_order: str):
    order = frappe.get_doc("Sales Order", sales_order)
    order.check_permission("read")
    names = frappe.get_all(REQUEST, filters={"sales_order": order.name}, order_by="creation desc", pluck="name")
    return [public_request(frappe.get_doc(REQUEST, n), True) for n in names]


def current(order, request_name, version):
    doc = pending(order.name, True)
    if (not doc or doc.name != request_name or str(doc.modified) != version
            or doc.sales_order != order.name):
        frappe.throw(_("The request changed or was already resolved. Reload to review the latest version."))
    return doc


def ensure_fresh(order, modified, doc=None):
    if str(order.modified) != modified:
        frappe.throw(_("The order changed while the dialog was open. Reload and review it again."))
    if doc and order.get(HISTORY_FIELD) != ELIGIBLE:
        before, proposal = json.loads(doc.original), json.loads(doc.proposal)
        if any(before[key] != proposal[key] for key in HEADER):
            frappe.throw(_(LOCK_MESSAGE))
    if doc and snapshot(order) != json.loads(doc.original):
        frappe.throw(_("The original details changed. Withdraw or reject this request and propose against the current order."))


def notify_forms(doc):
    # Signal open documents after commit. Each client reloads only permission-checked data.
    def notify(dt, name):
        frappe.publish_realtime("cm_sales_order_request", {"doctype": dt, "name": name},
                                doctype=dt, docname=name, after_commit=True)
    notify("Sales Order", doc.sales_order)
    original = json.loads(doc.original)
    affected = set()
    for revision in json.loads(doc.revisions):
        affected.update(changes(original, revision["proposal"]))
    if doc.approved:
        affected.update(changes(original, json.loads(doc.approved)))
    if affected:
        for name in frappe.get_all("Work Order", filters={"sales_order": doc.sales_order,
                "sales_order_item": ["in", list(affected)], "docstatus": ["<", 2]}, pluck="name"):
            notify("Work Order", name)


def finish(doc, status, remarks=None, approved=None):
    doc.status = status
    doc.pending_key = "resolved:" + doc.name
    doc.reviewed_by = frappe.session.user
    doc.reviewed_on = now()
    doc.remarks = remarks
    if status == "Cancelled":
        doc.flags.ignore_links = True
    if approved:
        doc.approved = frappe.as_json(approved)
    doc.save(ignore_permissions=True)
    notify_forms(doc)


@frappe.whitelist(methods=["POST"])
def submit_request(sales_order: str, modified: str, proposal, reason=None, request_name=None, version=None):
    order = get_order(sales_order, True)
    if reason is not None and not isinstance(reason, str):
        frappe.throw(_("Invalid request reason."))
    rights = access(order)
    if not rights.enabled:
        deny()
    if request_name:
        doc = current(order, request_name, version)
        if not (rights.approve or (rights.request and doc.requested_by == frappe.session.user)):
            deny()
        ensure_fresh(order, modified, doc)
    else:
        if not rights.request:
            deny()
        if pending(order.name, True):
            frappe.throw(_("Another request is pending. Reload to view it."))
        ensure_fresh(order, modified)
        doc = frappe.new_doc(REQUEST)
        doc.update(dict(sales_order=order.name, status="Pending", pending_key=order.name,
                        requested_by=frappe.session.user, original=frappe.as_json(snapshot(order))))
    proposed = validate(order, proposal)
    revisions = json.loads(doc.revisions or "[]")
    revisions.append(dict(user=frappe.session.user, date=now(), proposal=proposed, reason=reason))
    doc.update(dict(proposal=frappe.as_json(proposed), revisions=frappe.as_json(revisions), reason=reason))
    doc.save(ignore_permissions=True)
    notify_forms(doc)
    return doc.name


@frappe.whitelist(methods=["POST"])
def resolve(sales_order: str, request_name: str, version: str, action: str, remarks=None,
            modified=None, proposal=None, project_name=None):
    order = get_order(sales_order, True)
    doc = current(order, request_name, version)
    rights = access(order)
    if action == "Withdraw" and doc.requested_by == frappe.session.user:
        finish(doc, "Withdrawn")
    elif action == "Reject" and rights.approve:
        finish(doc, "Rejected", remarks)
    elif action == "Approve" and rights.approve and rights.enabled and doc.requested_by != frappe.session.user:
        ensure_fresh(order, modified, doc)
        final = validate(order, proposal if proposal is not None else json.loads(doc.proposal))
        apply(order, final, project_name)
        saved = frappe.get_doc("Sales Order", order.name, for_update=True)
        finish(doc, "Approved", remarks, snapshot(saved))
    else:
        deny()
    return doc.status


def apply(order, final, project_name):
    from cardmasters_app.cardmasters_app.api.sales_order import _apply_update, create_project_for_sales_order

    rows = []
    originals = {i.name: i.item_code for i in order.items}
    for row in final["rows"]:
        entry = dict(row, price_list_rate=row["rate"])
        # ERPNext does not change existing item codes in place.
        if row["docname"] and originals[row["docname"]] != row["item_code"]:
            entry["docname"] = None
        rows.append(entry)
    changed = final["customer"] != order.customer
    details = {k: final[k] for k in CUSTOMER_DETAIL_LINKS if final[k] != (None if changed else order.get(k) or None)}
    project = None
    settings = frappe.get_cached_doc("Cardmasters Settings")
    if not order.project and not settings.project_automation_disabled:
        codes = {r.item_code for r in settings.project_items_table}
        if any(r["item_code"] in codes or r["qty"] * r["rate"] >= (settings.item_price_threshold or 100000) for r in rows):
            if not project_name:
                frappe.throw(_("A project name is required for these items."))
            project = create_project_for_sales_order(project_name, order.branch)
    _apply_update("Sales Order", rows, order.name, new_project_name=project,
                  new_customer=final["customer"] if changed else None, expected_customer=order.customer,
                  expected_modified=str(order.modified), customer_details=details)


def _protected_details(order):
    # Desk handles schedule permissions. Keep dates and times in request snapshots
    # so an approval cannot silently overwrite a newer delivery schedule.
    details = snapshot(order)
    for row in details["rows"]:
        del row["delivery_date"], row["custom_delivery_time"]
    return details


def guard_form_edit(doc, method=None):
    previous = doc.get_doc_before_save()
    if not previous or previous.docstatus != 1 or doc.flags.ignore_permissions:
        return
    if _protected_details(previous) != _protected_details(doc) and not access(doc).approve:
        deny()


def cancel_pending(doc, method=None):
    request = pending(doc.name, True)
    if request:
        finish(request, "Cancelled", _("Sales Order cancelled."))
