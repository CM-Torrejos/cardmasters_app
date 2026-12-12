import frappe


def execute():
	# Match the list column's first row, including its tie-breaker for legacy rows.
	frappe.db.sql("""
		UPDATE `tabArtist Card` AS card
		SET first_artist = (
			SELECT artist FROM `tabMulti-Artist`
			WHERE parent = card.name AND parenttype = 'Artist Card' AND parentfield = 'artists'
			ORDER BY idx, name LIMIT 1
		)
	""")
