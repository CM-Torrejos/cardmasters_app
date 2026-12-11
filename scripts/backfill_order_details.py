"""Fill missing Sales Order artist details and Work Order delivery schedules."""

import argparse
from collections import defaultdict
import json
import os

import frappe
from frappe.utils import now_datetime


def sales_order_changes(cursor, size, lock):
    orders = frappe.db.sql("""
        SELECT so.name, so.docstatus, so.custom_artist_card_status AS status
        FROM `tabSales Order` so
        WHERE so.name > %s
          AND EXISTS (SELECT 1 FROM `tabArtist Card` c WHERE c.sales_order = so.name)
          AND (COALESCE(so.custom_artist_card_status, '') = '' OR NOT EXISTS (
              SELECT 1 FROM `tabMulti-Artist` a WHERE a.parent = so.name
              AND a.parenttype = 'Sales Order' AND a.parentfield = 'custom_artists'))
        ORDER BY so.name LIMIT %s""" + lock, (cursor, size), as_dict=True)
    if not orders:
        return

    names = [row.name for row in orders]
    cards = defaultdict(list)
    for order, card, state in frappe.db.sql("""
        SELECT sales_order, name, workflow_state FROM `tabArtist Card`
        WHERE sales_order IN %s ORDER BY sales_order, name""" + lock, (names,)):
        cards[order].append((card, state))
    card_names = [entries[0][0] for entries in cards.values() if len(entries) == 1]
    artists = defaultdict(list)
    if card_names:
        for card, artist in frappe.db.sql("""
            SELECT parent, artist FROM `tabMulti-Artist` WHERE parent IN %s
            AND parenttype = 'Artist Card' AND parentfield = 'artists'
            AND COALESCE(artist, '') != '' ORDER BY parent, idx, name""" + lock, (card_names,)):
            artists[card].append(artist)
    populated = {row[0] for row in frappe.db.sql("""
        SELECT parent FROM `tabMulti-Artist` WHERE parent IN %s
        AND parenttype = 'Sales Order' AND parentfield = 'custom_artists'""" + lock, (names,))}
    for order in orders:
        changes = {}
        linked = cards[order.name]
        if len(linked) == 1:
            card, state = linked[0]
            if state and not order.status:
                changes["custom_artist_card_status"] = state
            if order.name not in populated and artists[card]:
                changes["custom_artists"] = artists[card]
        yield order, changes, [card for card, _ in linked]


def work_order_changes(cursor, size, lock):
    # Backjobs can use a Dynamic Link. Respect its source type when present.
    rows = frappe.db.sql("""
        SELECT w.name, w.custom_delivery_date, w.custom_delivery_time,
               so.delivery_date, mr.schedule_date, so.name AS so_name, mr.name AS mr_name
        FROM `tabWork Order` w
        LEFT JOIN `tabSales Order` so ON so.name = CASE
            WHEN COALESCE(w.custom_document_id, '') != ''
                 AND w.custom_document IN ('Sales Order', 'Material Request')
            THEN IF(w.custom_document = 'Sales Order', w.custom_document_id, NULL)
            ELSE w.sales_order END
        LEFT JOIN `tabMaterial Request` mr ON mr.name = CASE
            WHEN COALESCE(w.custom_document_id, '') != ''
                 AND w.custom_document IN ('Sales Order', 'Material Request')
            THEN IF(w.custom_document = 'Material Request', w.custom_document_id, NULL)
            ELSE w.material_request END
        WHERE w.name > %s AND (w.custom_delivery_date IS NULL OR w.custom_delivery_time IS NULL)
        ORDER BY w.name LIMIT %s""" + lock, (cursor, size), as_dict=True)
    for row in rows:
        changes = {}
        source = None
        date = row.delivery_date or row.schedule_date
        if row.custom_delivery_date is None and date:
            changes["custom_delivery_date"] = date
            source = row.so_name if row.delivery_date else row.mr_name
        if row.custom_delivery_time is None:
            changes["custom_delivery_time"] = "17:30:00"
        yield row, changes, source


def run(site, apply, limit, audit):
    def record(**event):
        audit.write(json.dumps(event, default=str) + "\n")

    for dt, field in (("Artist Card", "artists"), ("Sales Order", "custom_artists")):
        df = frappe.get_meta(dt).get_field(field)
        if not df or (df.fieldtype, df.options) != ("Table MultiSelect", "Multi-Artist"):
            raise ValueError(f"Missing expected multiselect {dt}.{field} on {site}")
    # Validate both jobs before committing either.
    jobs = (("Sales Order", sales_order_changes), ("Work Order", work_order_changes))
    for _, scan in jobs:
        list(scan("", 1, ""))

    record(site=site, mode="apply" if apply else "preview", limit=limit)
    total = blocked = 0
    for doctype, scan in jobs:
        cursor = ""
        count = 0
        while limit is None or total < limit:
            size = 250 if limit is None else min(250, limit - total)
            batch = list(scan(cursor, size, " FOR UPDATE" if apply else ""))
            if not batch:
                break
            for row, changes, source in batch:
                if doctype == "Sales Order" and len(source) > 1:
                    record(doctype=doctype, name=row.name, skipped="multiple Artist Cards", cards=source)
                    blocked += 1
                if not changes:
                    continue
                record(doctype=doctype, name=row.name, source=source, fill=changes)
                if apply:
                    fields = changes.copy()
                    for idx, artist in enumerate(fields.pop("custom_artists", []), 1):
                        frappe.get_doc(dict(
                            doctype="Multi-Artist", parenttype=doctype, parent=row.name,
                            parentfield="custom_artists", artist=artist, idx=idx, docstatus=row.docstatus,
                        )).db_insert()
                    fields["modified"] = now_datetime()
                    frappe.db.set_value(doctype, row.name, fields)
                count += 1
                total += 1
            cursor = batch[-1][0].name
            if apply:
                audit.flush()
                os.fsync(audit.fileno())
                frappe.db.commit()
                record(doctype=doctype, committed_through=cursor, updated=count)
        print(f"{doctype}: {'updated' if apply else 'would update'} {count}")
    record(total=total, ambiguous_sales_orders=blocked)
    print(f"Sales Orders skipped for multiple Artist Cards: {blocked}")
    return 1 if blocked else 0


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
            return run(args.site, args.apply, args.limit, audit)
    finally:
        frappe.db.rollback()
        frappe.destroy()


if __name__ == "__main__":
    raise SystemExit(main())
