"""Backfill delivery schedules on Sales Orders, Work Orders, and Artist Cards."""

import argparse
import json
import os

import frappe


# Table and column names are fixed here. A source of None fills SQL NULL times.
JOBS = {
    "so_delivery_time": (
        ("Sales Order", "custom_delivery_time", None),
        ("Sales Order Item", "custom_delivery_time", None),
    ),
    "production_delivery_time": (
        ("Work Order", "custom_delivery_time", None),
        ("Artist Card", "delivery_time", None),
    ),
    "deadline_delivery_date": (
        ("Work Order", "custom_delivery_date", "custom_deadline"),
        ("Artist Card", "delivery_date", "deadline"),
    ),
}


def run(job, site, apply, limit, audit):
    def record(**values):
        audit.write(json.dumps(values, default=str) + "\n")

    targets = JOBS[job]
    record(job=job, site=site, mode="apply" if apply else "preview", limit=limit)
    # Check both tables even for limited runs, before committing the first batch.
    for doctype, field, source in targets:
        for column in (field, source):
            if column and not frappe.db.has_column(doctype, column):
                raise ValueError(f"{site} is missing {doctype}.{column}")

    total = 0
    counts = {}
    for doctype, field, source in targets:
        counts[doctype] = 0
        table = f"`tab{doctype}`"
        proposed = f"DATE({source})" if source else "'00:00:00'"
        condition = (f"{source} IS NOT NULL AND NOT ({field} <=> {proposed})"
                     if source else f"{field} IS NULL")
        parent_column = ", parent" if doctype == "Sales Order Item" else ""
        lock = " FOR UPDATE" if apply else ""
        cursor = ""
        while limit is None or total < limit:
            size = 250 if limit is None else min(250, limit - total)
            rows = frappe.db.sql(
                f"""SELECT name, {field} AS old_value, {proposed} AS new_value {parent_column}
                    FROM {table} WHERE name > %s AND {condition}
                    ORDER BY name LIMIT %s{lock}""",
                (cursor, size), as_dict=True,
            )
            if not rows:
                break
            cursor = rows[-1].name
            for row in rows:
                record(doctype=doctype, name=row.name, field=field,
                       before=row.old_value, after=row.new_value)
            if apply:
                audit.flush()
                os.fsync(audit.fileno())
                frappe.db.sql(
                    f"UPDATE {table} SET {field} = {proposed} WHERE name IN %s AND {condition}",
                    ([row.name for row in rows],),
                )
                for row in rows:
                    frappe.clear_document_cache(doctype, row.name)
                if parent_column:
                    for parent in {row.parent for row in rows}:
                        frappe.clear_document_cache("Sales Order", parent)
                frappe.db.commit()
                record(doctype=doctype, committed_through=cursor, count=len(rows))
                audit.flush()
            counts[doctype] += len(rows)
            total += len(rows)
        print(f"{doctype}: {'updated' if apply else 'would update'} {counts[doctype]}")
    record(total=total, by_doctype=counts)
    return counts


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("job", choices=JOBS)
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
            run(args.job, args.site, args.apply, args.limit, audit)
    finally:
        frappe.db.rollback()
        frappe.destroy()


if __name__ == "__main__":
    main()
