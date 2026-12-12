# Copyright (c) 2025, Shan Torrejos and Contributors
# See license.txt

import frappe
from frappe.tests.utils import FrappeTestCase


class TestArtistCard(FrappeTestCase):
	def test_sort_uses_first_selected_artist(self):
		card = frappe.new_doc("Artist Card")
		for artists, expected in [
			(["Zulu", "Alpha"], "Zulu"),
			(["Alpha", "Zulu"], "Alpha"),
			([], None),
		]:
			card.set("artists", [{"artist": artist} for artist in artists])
			card.validate()
			self.assertEqual(card.first_artist, expected)
