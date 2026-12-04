"""Fill blank Sales Order payment methods from active Credit Memos and PO details."""

import argparse
import json
import os

import frappe


def run(site, apply, limit, audit):
    def record(**event):
        audit.write(json.dumps(event) + "\n")

    record(site=site, mode="apply" if apply else "preview", limit=limit)
    counts = {"Credit Memo": 0, "Credit": 0, "Cash": 0}
    total = 0
    cursor = ""
    lock = " FOR UPDATE" if apply else ""
    while limit is None or total < limit:
        size = 250 if limit is None else min(250, limit - total)
        rows = frappe.db.sql(
            """SELECT name, custom_payment_method, po_no, custom_po_to_follow
               FROM `tabSales Order`
               WHERE name > %s AND COALESCE(custom_payment_method, '') REGEXP '^[[:space:]]*$'
               ORDER BY name LIMIT %s""" + lock,
            (cursor, size), as_dict=True,
        )
        if not rows:
            break
        cursor = rows[-1].name
        # Sales Order payment validation accepts draft and submitted Credit Memos.
        names = [row.name for row in rows]
        memos = frappe.db.sql(
            """SELECT sales_order FROM `tabCredit Memo`
               WHERE sales_order IN %s AND docstatus < 2""" + lock, (names,),
        )
        with_memo = {order for (order,) in memos}
        groups = {method: [] for method in counts}
        for row in rows:
            if row.name in with_memo:
                method = "Credit Memo"
            elif (row.po_no or "").strip() or row.custom_po_to_follow:
                method = "Credit"
            else:
                method = "Cash"
            groups[method].append(row.name)
            counts[method] += 1
            record(name=row.name, before=row.custom_payment_method, after=method)
        if apply:
            audit.flush()
            os.fsync(audit.fileno())
            for method, orders in groups.items():
                if orders:
                    frappe.db.sql(
                        "UPDATE `tabSales Order` SET custom_payment_method = %s WHERE name IN %s",
                        (method, orders),
                    )
            for name in names:
                frappe.clear_document_cache("Sales Order", name)
            frappe.db.commit()
            record(committed_through=cursor, count=len(rows))
        total += len(rows)
    record(total=total, by_method=counts)
    print(f"{'Updated' if apply else 'Would update'} {total} Sales Orders. "
          + ", ".join(f"{method}: {count}" for method, count in counts.items()))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--site", required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--limit", type=int)
    args = parser.parse_args()
    if args.limit is not None and args.limit < 1:
        parser.error("--limit must be positive")
    frappe.init(site=args.site)
    frappe.connect()
    try:
        with open(args.output, "x") as audit:
            run(args.site, args.apply, args.limit, audit)
    finally:
        frappe.db.rollback()
        frappe.destroy()


if __name__ == "__main__":
    main()
