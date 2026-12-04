"""Set CARDMASTERS CDO sales defaults on enabled items under RAW MATERIALS."""

import argparse
import json
import os
from collections import defaultdict

import frappe
from frappe.utils import now_datetime


COMPANY = "CARDMASTERS CDO"
COST_CENTER = "RETAIL - CM CDO"
INCOME_ACCOUNT = "4105 - SALES - RETAIL - CM CDO"
GROUP = "RAW MATERIALS"
DEFAULTS = {"selling_cost_center": COST_CENTER, "income_account": INCOME_ACCOUNT}


def validate_targets():
    if not frappe.db.exists("Company", COMPANY):
        raise ValueError(f"Missing company {COMPANY}")
    filters = {"company": COMPANY, "disabled": 0, "is_group": 0}
    if not frappe.db.exists("Cost Center", dict(filters, name=COST_CENTER)):
        raise ValueError(f"Missing or unusable selling cost center for {COMPANY}: {COST_CENTER}")
    if not frappe.db.exists("Account", dict(filters, name=INCOME_ACCOUNT, root_type="Income")):
        raise ValueError(f"Missing or unusable income account for {COMPANY}: {INCOME_ACCOUNT}")
    bounds = frappe.db.get_value("Item Group", GROUP, ["lft", "rgt"])
    if not bounds or not bounds[0] or bounds[1] <= bounds[0]:
        raise ValueError(f"Missing or invalid Item Group: {GROUP}")
    return bounds


def run(site, apply, limit, audit):
    def record(**data):
        audit.write(json.dumps(data) + "\n")

    left, right = validate_targets()
    record(site=site, mode="apply" if apply else "preview", limit=limit,
           item_group=GROUP, company=COMPANY, defaults=DEFAULTS)
    inserted = updated = blocked = 0
    lock = " FOR UPDATE" if apply else ""
    cursor = ""
    while limit is None or inserted + updated + blocked < limit:
        items = frappe.db.sql("""
            SELECT i.name FROM `tabItem` i
            JOIN `tabItem Group` g ON g.name = i.item_group
            WHERE i.disabled = 0 AND g.lft >= %s AND g.rgt <= %s AND i.name > %s
            ORDER BY i.name LIMIT 250
        """ + lock, (left, right, cursor))
        if not items:
            break
        names = [name for (name,) in items]
        by_item = defaultdict(list)
        for row in frappe.db.sql("""
            SELECT name, parent, idx, company, selling_cost_center, income_account
            FROM `tabItem Default`
            WHERE parent IN %s AND parenttype = 'Item' AND parentfield = 'item_defaults'
            ORDER BY parent, idx, name
        """ + lock, (names,), as_dict=True):
            by_item[row.parent].append(row)

        changes = []
        for name in names:
            cursor = name
            rows = by_item[name]
            targets = [row for row in rows if row.company == COMPANY]
            if len(targets) > 1:
                record(item=name, issue="Multiple defaults for company", rows=[r.name for r in targets])
                blocked += 1
            elif not targets:
                idx = max((r.idx or 0 for r in rows), default=0) + 1
                record(item=name, action="insert", idx=idx, after=DEFAULTS)
                changes.append((name, None, idx))
                inserted += 1
            else:
                row = targets[0]
                before = {key: row[key] for key in DEFAULTS}
                if before != DEFAULTS:
                    record(item=name, action="update", row=row.name, before=before, after=DEFAULTS)
                    changes.append((name, row.name, row.idx))
                    updated += 1
            if limit is not None and inserted + updated + blocked >= limit:
                break

        if apply and changes:
            audit.flush()
            os.fsync(audit.fileno())
            for name, row_name, idx in changes:
                if row_name:
                    frappe.db.set_value("Item Default", row_name, dict(DEFAULTS))
                else:
                    frappe.get_doc(dict(doctype="Item Default", parent=name, parenttype="Item",
                                        parentfield="item_defaults", company=COMPANY, idx=idx,
                                        **DEFAULTS)).db_insert()
                frappe.db.set_value("Item", name, "modified", now_datetime())
                frappe.clear_document_cache("Item", name)
            frappe.db.commit()
            record(committed_through=cursor, count=len(changes))
        else:
            frappe.db.rollback()

    record(inserts=inserted, updates=updated, blocked=blocked)
    print(f"{'Apply' if apply else 'Preview'}: {inserted} rows to add, "
          f"{updated} existing rows to correct, {blocked} items with duplicate rows.")
    return 1 if blocked else 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--site", required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument("--limit", type=int)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    if args.limit is not None and args.limit < 1:
        parser.error("--limit must be positive")
    frappe.init(site=args.site)
    frappe.connect()
    try:
        with open(args.output, "x") as audit:
            return run(args.site, args.apply, args.limit, audit)
    finally:
        frappe.db.rollback()
        frappe.destroy()


if __name__ == "__main__":
    raise SystemExit(main())
