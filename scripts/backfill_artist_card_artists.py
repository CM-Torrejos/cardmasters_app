"""Append missing legacy Artist Card assignments to the Artists multiselect."""

import argparse
import json
import os

import frappe
from frappe.utils import now_datetime


def run(site, apply, limit, audit):
    def record(**event):
        audit.write(json.dumps(event) + "\n")

    record(site=site, mode="apply" if apply else "preview", limit=limit)
    table = frappe.get_meta("Artist Card").get_field("artists")
    if not table or (table.fieldtype, table.options) != ("Table MultiSelect", "Multi-Artist"):
        raise RuntimeError("Migrate the site's Artist Card schema before running the backfill.")

    cursor = ""
    changed = blocked = added = 0
    lock = " FOR UPDATE" if apply else ""
    while limit is None or changed + blocked < limit:
        cards = frappe.db.sql(
            """SELECT name, artist, artist_2, artist_3, docstatus FROM `tabArtist Card`
               WHERE name > %s AND (COALESCE(artist, '') != '' OR
                   COALESCE(artist_2, '') != '' OR COALESCE(artist_3, '') != '')
               ORDER BY name LIMIT 250""" + lock, (cursor,), as_dict=True,
        )
        if not cards:
            break
        names = [card.name for card in cards]
        current = {name: set() for name in names}
        last_idx = dict.fromkeys(names, 0)
        for parent, artist, idx in frappe.db.sql(
            """SELECT parent, artist, idx FROM `tabMulti-Artist` WHERE parent IN %s
               AND parenttype='Artist Card' AND parentfield='artists'""" + lock, (names,),
        ):
            current[parent].add(artist)
            last_idx[parent] = max(last_idx[parent], idx or 0)

        assignments = {
            card.name: list(dict.fromkeys(a for a in (card.artist, card.artist_2, card.artist_3) if a))
            for card in cards
        }
        candidates = {artist for artists in assignments.values() for artist in artists}
        valid = {name for (name,) in frappe.db.sql(
            "SELECT name FROM `tabArtist` WHERE name IN %s" + lock, (list(candidates),),
        )}
        batch = []
        for card in cards:
            cursor = card.name
            missing = [artist for artist in assignments[card.name] if artist not in current[card.name]]
            invalid = [artist for artist in assignments[card.name] if artist not in valid]
            if invalid:
                record(name=card.name, missing_artist_records=invalid)
                blocked += 1
            elif missing:
                record(name=card.name, append=missing)
                if apply:
                    for idx, artist in enumerate(missing, last_idx[card.name] + 1):
                        frappe.get_doc(dict(
                            doctype="Multi-Artist", parenttype="Artist Card", parentfield="artists",
                            parent=card.name, artist=artist, idx=idx, docstatus=card.docstatus,
                        )).db_insert()
                    # Make stale open forms reload before they can overwrite the new children.
                    updates = {"modified": now_datetime()}
                    if not current[card.name] and frappe.get_meta("Artist Card").has_field("first_artist"):
                        updates["first_artist"] = missing[0]
                    frappe.db.set_value("Artist Card", card.name, updates)
                    batch.append(card.name)
                added += len(missing)
                changed += 1
            if limit is not None and changed + blocked >= limit:
                break
        if apply:
            audit.flush()
            os.fsync(audit.fileno())
            frappe.db.commit()
            for name in batch:
                frappe.clear_document_cache("Artist Card", name)
            record(committed_through=cursor, cards=len(batch))

    record(cards=changed, artist_links=added, blocked=blocked)
    print(f"{'Added' if apply else 'Would add'} {added} artist links across {changed} Artist Cards. "
          f"Blocked cards: {blocked}.")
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
