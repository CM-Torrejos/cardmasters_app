"""Fill blank Sales Order Production Branch values from the order's branch."""

import argparse
import json
import os

import frappe


def run(site, apply, limit, audit):
    def record(**event):
        audit.write(json.dumps(event) + "\n")

    record(site=site, mode="apply" if apply else "preview", limit=limit)
    blank_target = "COALESCE(custom_production_branch, '') REGEXP '^[[:space:]]*$'"
    blank_source = "COALESCE(branch, '') REGEXP '^[[:space:]]*$'"
    skipped = frappe.db.sql(
        f"SELECT COUNT(*) FROM `tabSales Order` WHERE {blank_target} AND {blank_source}"
    )[0][0]
    total = 0
    cursor = ""
    lock = " FOR UPDATE" if apply else ""
    while limit is None or total < limit:
        size = 250 if limit is None else min(250, limit - total)
        rows = frappe.db.sql(
            f"""SELECT name, custom_production_branch, branch
                FROM `tabSales Order`
                WHERE name > %s AND {blank_target} AND NOT ({blank_source})
                ORDER BY name LIMIT %s""" + lock,
            (cursor, size), as_dict=True,
        )
        if not rows:
            break
        cursor = rows[-1].name
        for row in rows:
            record(name=row.name, before=row.custom_production_branch, after=row.branch)
        if apply:
            audit.flush()
            os.fsync(audit.fileno())
            names = [row.name for row in rows]
            frappe.db.sql(
                "UPDATE `tabSales Order` SET custom_production_branch = branch WHERE name IN %s",
                (names,),
            )
            for name in names:
                frappe.clear_document_cache("Sales Order", name)
            frappe.db.commit()
            record(committed_through=cursor, count=len(rows))
        total += len(rows)
    record(total=total, skipped_missing_branch=skipped)
    print(f"{'Updated' if apply else 'Would update'} {total} Sales Orders. "
          f"{skipped} orders have both branches blank.")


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
