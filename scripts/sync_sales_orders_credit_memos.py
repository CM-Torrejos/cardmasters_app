"""Backfill Sales Order amounts and Credit Memo branch and date in batches."""

import argparse
import json
import os
from collections import Counter, defaultdict
from decimal import Decimal

import frappe

from cardmasters_app.cardmasters_app.services.outstanding_balance import existing_order_outstanding, memo_amounts


# (retained memo, memo to cancel). Only these two legacy pairs were approved.
MERGE_PAIRS = {
    "SO-035649": ("CM26-00005", "CM26-00006"),
    "SO-044316": ("CM26-00074", "CM26-00083"),
}


def changed_fields(doctype, row, expected):
    after = {key: value for key, value in expected.items() if row[key] != value}
    if after:
        return {
            "doctype": doctype, "name": row.name,
            "before": {key: row[key] for key in after}, "after": after,
        }


def cancel_duplicate(change):
    memo = frappe.get_doc("Credit Memo", change["name"], for_update=True)
    if memo.sales_order != change["sales_order"] or MERGE_PAIRS[memo.sales_order][1] != memo.name:
        raise ValueError(f"Unexpected duplicate Credit Memo: {memo.name}")
    # Keep native cancellation checks. This repair of an existing link is not new customer history.
    previous = frappe.flags.get("so_cm_sync_duplicate")
    frappe.flags.so_cm_sync_duplicate = memo
    try:
        memo.cancel()
    finally:
        frappe.flags.so_cm_sync_duplicate = previous


def sponsorship_issue(order, commercial_amounts):
    negative = {name: value for name, value in commercial_amounts.items() if value < 0}
    if negative:
        return {"message": "Approved sponsorship exceeds the Sales Order total; review before retrying",
                "grand_total": order.grand_total, "commercial_amounts": negative}


def order_changes(order, memos):
    submitted = [memo for memo in memos if memo.docstatus == 1]
    approved = {memo.name: memo_amounts(order.grand_total, memo) for memo in submitted}
    issue = sponsorship_issue(order, {name: values["commercial_amount"] for name, values in approved.items()})
    if issue:
        return [], issue
    amount = approved[submitted[0].name]["commercial_amount"] if submitted else order.grand_total
    memo_fields = {memo.name: {"branch": order.branch, "so_date": order.transaction_date}
                   for memo in memos}
    issue = None
    cancellation = None
    if order.name in MERGE_PAIRS and len(submitted) > 1:
        keep, cancel = MERGE_PAIRS[order.name]
        active = {memo.name for memo in memos if memo.docstatus != 2}
        if active != {keep, cancel} or len(submitted) != 2:
            issue = {"message": "Active memos differ from the approved pair", "active": sorted(active)}
        elif any(m.sponsored_amount is None or
                 (m.sponsored_amount == 0 and m.commercial_amount == 0 and m.amount)
                 for m in submitted):
            issue = {"message": "Missing sponsored amount or unconverted legacy memo", "memos": [keep, cancel]}
        else:
            sponsored = sum(Decimal(str(m.sponsored_amount)) for m in submitted)
            amount = float(Decimal(str(order.grand_total)) - sponsored)
            issue = sponsorship_issue(order, {keep: amount})
            if issue:
                return [], issue
            memo_fields[keep].update(sponsored_amount=float(sponsored), commercial_amount=amount)
            cancellation = {
                "action": "cancel", "doctype": "Credit Memo", "name": cancel,
                "sales_order": order.name, "retained_memo": keep,
                "source_sponsored_amounts": {m.name: m.sponsored_amount for m in submitted},
                "merged_sponsored_amount": float(sponsored), "merged_commercial_amount": amount,
                "before": {"docstatus": 1}, "after": {"docstatus": 2},
            }
    elif len({values["sponsored_amount"] for values in approved.values()}) > 1:
        issue = {"message": "Conflicting submitted sponsored amounts",
                 "memos": approved}

    if not issue and not cancellation:
        for memo in memos:
            if memo.docstatus < 2:
                memo_fields[memo.name].update(memo_amounts(order.grand_total, memo))

    changes = []
    for memo in memos:
        change = changed_fields("Credit Memo", memo, memo_fields[memo.name])
        if change:
            changes.append(change)
    if cancellation:
        changes.append(cancellation)

    if issue:
        expected = {"custom_outstanding_balance": 0} if order.status == "Closed" else {}
    else:
        balance = existing_order_outstanding(order.name, order.status, amount, order.advance_paid)
        expected = {"custom_commercial_amount": amount, "custom_outstanding_balance": round(balance, 9)}
    change = changed_fields("Sales Order", order, expected)
    if change:
        changes.append(change)
    return changes, issue


def commercial_amount_changes(order, memos):
    changes = []
    submitted = {}
    for memo in memos:
        expected = memo_amounts(order.grand_total, memo)
        change = changed_fields("Credit Memo", memo, expected)
        if change:
            changes.append(change)
        if memo.docstatus == 1:
            submitted[memo.name] = expected["commercial_amount"]

    issue = sponsorship_issue(order, submitted)
    if issue:
        return [], issue
    if len(set(submitted.values())) > 1:
        return changes, {"message": "Conflicting submitted sponsorships", "commercial_amounts": submitted}

    amount = next(iter(submitted.values()), order.grand_total)
    if order.custom_commercial_amount != amount:
        balance = existing_order_outstanding(order.name, order.status, amount, order.advance_paid)
        changes.append(changed_fields("Sales Order", order, {
            "custom_commercial_amount": amount, "custom_outstanding_balance": round(balance, 9),
        }))
    return changes, None


def run(apply, limit, report, merges_only=False, amounts_only=False):
    def log(**record):
        report.write(json.dumps(record, default=str) + "\n")

    counts = Counter()
    lock = " FOR UPDATE" if apply else ""
    log(site=frappe.local.site, mode="apply" if apply else "preview", limit=limit, merges_only=merges_only, amounts_only=amounts_only)
    if not merges_only:
        for memo in frappe.db.sql("""
            SELECT cm.name, cm.sales_order FROM `tabCredit Memo` cm
            LEFT JOIN `tabSales Order` so ON cm.sales_order = so.name
            WHERE so.name IS NULL ORDER BY cm.name
        """, as_dict=True):
            log(issue="Missing linked Sales Order", **memo)
            counts["issues"] += 1
    frappe.db.rollback()

    plan_changes = commercial_amount_changes if amounts_only else order_changes
    order_filter = " AND name IN %(merge_orders)s" if merges_only else ""
    cursor = ""
    while limit is None or counts["changed_groups"] < limit:
        orders = frappe.db.sql("""
            SELECT name, branch, transaction_date, status, grand_total, advance_paid,
                   custom_commercial_amount, custom_outstanding_balance
            FROM `tabSales Order` WHERE name > %(cursor)s
        """ + order_filter + " ORDER BY name LIMIT 200" + lock,
            {"cursor": cursor, "merge_orders": tuple(MERGE_PAIRS)}, as_dict=True)
        if not orders:
            break
        memos = defaultdict(list)
        for memo in frappe.db.sql("""
            SELECT name, sales_order, branch, so_date, docstatus, amount, sponsored_amount, commercial_amount
            FROM `tabCredit Memo` WHERE sales_order IN %s ORDER BY sales_order, name
        """ + lock, ([row.name for row in orders],), as_dict=True):
            memos[memo.sales_order].append(memo)

        batch = []
        for order in orders:
            cursor = order.name
            counts["scanned"] += 1
            changes, issue = plan_changes(order, memos[order.name])
            if issue:
                log(issue=issue, sales_order=order.name)
                counts["issues"] += 1
            if changes:
                counts["changed_groups"] += 1
                batch.extend(changes)
                if counts["changed_groups"] == limit:
                    break

        for change in batch:
            log(batch_end=cursor, **change)
            if change.get("action") == "cancel":
                print(f"{change['sales_order']}: keep {change['retained_memo']}, cancel {change['name']}, "
                      f"sponsored {change['merged_sponsored_amount']}, commercial {change['merged_commercial_amount']}")
        for doctype, name in {(change["doctype"], change["name"]) for change in batch}:
            counts[doctype] += 1
        report.flush()
        if apply and batch:
            os.fsync(report.fileno())
            for change in batch:
                if change.get("action") == "cancel":
                    cancel_duplicate(change)
                    continue
                frappe.db.set_value(change["doctype"], change["name"], change["after"],
                                    update_modified=False)
            frappe.db.commit()
            log(committed_batch_end=cursor)
        else:
            frappe.db.rollback()
        print(f"Scanned {counts['scanned']} orders, found changes in {counts['changed_groups']} groups")
    log(summary=dict(counts))
    print(f"{'Applied' if apply else 'Preview'}: {counts['Sales Order']} Sales Orders, "
          f"{counts['Credit Memo']} Credit Memos, {counts['issues']} data issues.")
    return 1 if counts["issues"] else 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--site", required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--limit", type=int)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--amounts-only", action="store_true")
    modes.add_argument("--merges-only", action="store_true", help="Check just the two approved Sales Orders")
    args = parser.parse_args()
    if args.limit is not None and args.limit < 1:
        parser.error("--limit must be positive")
    frappe.init(site=args.site)
    frappe.connect()
    try:
        if args.apply:
            frappe.set_user("Administrator")
        with open(args.output, "x") as report:
            return run(args.apply, args.limit, report, args.merges_only, args.amounts_only)
    finally:
        frappe.db.rollback()
        frappe.destroy()


if __name__ == "__main__":
    raise SystemExit(main())
