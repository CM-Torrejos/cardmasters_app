from unittest import TestCase
from unittest.mock import Mock, patch

import frappe

from cardmasters_app.cardmasters_app.services.subcontracting_progress import apply_received_progress


class TestSubcontractingProgress(TestCase):
	def setUp(self):
		self.wo = frappe._dict(name="WO", docstatus=1, is_new=Mock(return_value=False))
		self.wo.operations = [
			frappe._dict(is_subcontracting_operation=1, custom_progress="On Hold"),
			frappe._dict(is_subcontracting_operation=1, custom_progress="Done"),
			frappe._dict(is_subcontracting_operation=0, custom_progress="In Progress"),
		]
		self.query = self.enterContext(patch("frappe.db.sql"))

	def test_excess_on_one_line_does_not_cover_another_or_a_draft(self):
		over = frappe._dict(docstatus=1, qty=5, accepted_qty=6)
		for lines in ([], [over, frappe._dict(docstatus=1, qty=5, accepted_qty=4)],
			[over, frappe._dict(docstatus=0, qty=1, accepted_qty=0)]):
			self.query.return_value = lines
			self.assertFalse(apply_received_progress(self.wo))
			self.assertEqual(self.wo.operations[0].custom_progress, "On Hold")

	def test_only_checked_rows_change_and_repeating_does_not_write_again(self):
		self.query.return_value = [frappe._dict(docstatus=1, qty=5, accepted_qty=5)]
		self.assertTrue(apply_received_progress(self.wo))
		self.assertEqual([r.custom_progress for r in self.wo.operations], ["Done", "Done", "In Progress"])
		self.assertFalse(apply_received_progress(self.wo))
		self.query.assert_called_once()
