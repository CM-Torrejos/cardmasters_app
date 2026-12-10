"""Fill empty Work Order artist assignments from the Sales Order's Artist Card."""

import argparse
import json
import os
from collections import Counter, defaultdict

import frappe
from frappe.utils import now_datetime


def run(site, apply, limit, audit):
    def record(**event):
        audit.write(json.dumps(event) + "\n")

    for doctype, field in (("Work Order", "custom_artists_assigned"), ("Artist Card", "artists")):
        table = frappe.get_meta(doctype).get_field(field)
        if not table or (table.fieldtype, table.options) != ("Table MultiSelect", "Multi-Artist"):
            raise RuntimeError(f"Migrate the site before running this job: {doctype}.{field} is missing or incompatible.")

    counts = Counter()
    lock = " FOR UPDATE" if apply else ""
    cursor = ""
    record(site=site, mode="apply" if apply else "preview", limit=limit)
    while limit is None or counts["changed"] < limit:
        orders = frappe.db.sql("""
            SELECT name, sales_order, custom_document, custom_document_id, custom_artist_card, docstatus
            FROM `tabWork Order` WHERE name > %s AND
                (COALESCE(sales_order, '') != '' OR
                 (custom_document = 'Sales Order' AND COALESCE(custom_document_id, '') != ''))
            ORDER BY name LIMIT 200
        """ + lock, cursor, as_dict=True)
        if not orders:
            break
        occupied = {name for (name,) in frappe.db.sql("""
            SELECT parent FROM `tabMulti-Artist` WHERE parenttype='Work Order'
            AND parentfield='custom_artists_assigned' AND parent IN %s
        """ + lock, ([order.name for order in orders],))}
        sales_orders = {
            order.sales_order or order.custom_document_id for order in orders if order.name not in occupied
        }
        cards = defaultdict(list)
        artists = defaultdict(list)
        invalid = defaultdict(list)
        if sales_orders:
            card_rows = frappe.db.sql("""
                SELECT sales_order, name FROM `tabArtist Card` WHERE sales_order IN %s
                AND docstatus < 2 ORDER BY name
            """ + lock, (sorted(sales_orders),))
            for so, card in card_rows:
                cards[so].append(card)
            if card_rows:
                for card, artist, valid in frappe.db.sql("""
                    SELECT m.parent, m.artist, a.name FROM `tabMulti-Artist` m
                    LEFT JOIN `tabArtist` a ON a.name=m.artist
                    WHERE m.parenttype='Artist Card' AND m.parentfield='artists'
                    AND m.parent IN %s AND COALESCE(m.artist, '') != ''
                    ORDER BY m.parent, m.idx, m.name
                """ + lock, ([card for _, card in card_rows],)):
                    values = artists[card] if valid else invalid[card]
                    if artist not in values:
                        values.append(artist)

        changed = []
        for order in orders:
            cursor = order.name
            counts["scanned"] += 1
            if order.name in occupied:
                counts["already_assigned"] += 1
                continue
            so = order.sales_order or order.custom_document_id
            matches = cards[so]
            if not matches:
                counts["no_active_card"] += 1
                continue
            if order.custom_artist_card in matches:
                card = order.custom_artist_card
            elif len(matches) == 1:
                card = matches[0]
            else:
                record(work_order=order.name, sales_order=so, ambiguous_cards=matches)
                counts["issues"] += 1
                continue
            if invalid[card]:
                record(work_order=order.name, artist_card=card, missing_artist_records=invalid[card])
                counts["issues"] += 1
                continue
            if not artists[card]:
                counts["empty_card"] += 1
                continue

            record(work_order=order.name, sales_order=so, artist_card=card, before=[], after=artists[card])
            if apply:
                for idx, artist in enumerate(artists[card], 1):
                    frappe.get_doc(dict(
                        doctype="Multi-Artist", parenttype="Work Order", parentfield="custom_artists_assigned",
                        parent=order.name, artist=artist, idx=idx, docstatus=order.docstatus,
                    )).db_insert()
                frappe.db.set_value("Work Order", order.name, "modified", now_datetime())
            changed.append(order.name)
            counts["changed"] += 1
            counts["artist_links"] += len(artists[card])
            if counts["changed"] == limit:
                break

        if apply and changed:
            audit.flush()
            os.fsync(audit.fileno())
            frappe.db.commit()
            for name in changed:
                frappe.clear_document_cache("Work Order", name)
            record(committed_through=cursor, work_orders=len(changed))
        else:
            frappe.db.rollback()

    record(summary=dict(counts))
    print(f"{'Applied' if apply else 'Preview'}: {counts['changed']} Work Orders, "
          f"{counts['artist_links']} artist links, {counts['issues']} issues. "
          f"Skipped {counts['already_assigned']} populated orders, {counts['no_active_card']} without "
          f"an active card and {counts['empty_card']} with an empty card.")
    return 1 if counts["issues"] else 0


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
        if args.apply:
            frappe.set_user("Administrator")
        with open(args.output, "x") as audit:
            return run(args.site, args.apply, args.limit, audit)
    finally:
        frappe.db.rollback()
        frappe.destroy()


if __name__ == "__main__":
    raise SystemExit(main())
