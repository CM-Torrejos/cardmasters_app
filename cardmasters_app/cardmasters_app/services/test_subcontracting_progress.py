from unittest import TestCase
from unittest.mock import Mock, patch

import frappe

from cardmasters_app.cardmasters_app.services.subcontracting_progress import apply_received_progress


class TestSubcontractingProgress(TestCase):
	def setUp(self):
		self.wo = frappe._dict(name="WO", docstatus=1, is_new=Mock(return_value=False))
		self.wo.operations = [
			frappe._dict(operation="Outsourced", is_subcontracting_operation=0, custom_progress="On Hold"),
			frappe._dict(operation="Outsourced", is_subcontracting_operation=1, custom_progress="Done"),
			frappe._dict(operation="Assembly", is_subcontracting_operation=1, custom_progress="In Progress"),
		]
		master_flags = {("Operation", name, "is_subcontracting_operation"): flag
			for name, flag in (("Outsourced", 1), ("Assembly", 0))}
		self.enterContext(patch("frappe.get_cached_value", side_effect=lambda *key: master_flags[key]))
		self.query = self.enterContext(patch("frappe.db.sql"))

	def test_excess_on_one_line_does_not_cover_another_or_a_draft(self):
		over = frappe._dict(docstatus=1, qty=5, accepted_qty=6)
		for lines in ([], [over, frappe._dict(docstatus=1, qty=5, accepted_qty=4)],
			[over, frappe._dict(docstatus=0, qty=1, accepted_qty=0)]):
			self.query.return_value = lines
			self.assertFalse(apply_received_progress(self.wo))
			self.assertEqual(self.wo.operations[0].custom_progress, "On Hold")

	def test_master_flags_override_row_flags_and_repeating_does_not_write_again(self):
		self.query.return_value = [frappe._dict(docstatus=1, qty=5, accepted_qty=5)]
		self.assertTrue(apply_received_progress(self.wo))
		self.assertEqual([r.custom_progress for r in self.wo.operations], ["Done", "Done", "In Progress"])
		self.assertFalse(apply_received_progress(self.wo))
		self.query.assert_called_once()
