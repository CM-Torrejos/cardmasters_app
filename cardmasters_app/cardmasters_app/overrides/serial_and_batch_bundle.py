import frappe
from erpnext.stock.doctype.serial_and_batch_bundle.serial_and_batch_bundle import SerialandBatchBundle


class CustomSerialAndBatchBundle(SerialandBatchBundle):
	def get_valuation_rate_for_return_entry(self, return_against):
		"""ERPNext v15's return field map omits subcontracting_receipt_item."""
		if self.voucher_type != "Subcontracting Receipt" or not self.voucher_detail_no:
			return super().get_valuation_rate_for_return_entry(return_against)

		detail = frappe.db.get_value("Subcontracting Receipt Item", self.voucher_detail_no,
			"subcontracting_receipt_item")
		if not detail:
			# Supplied material entries use a different table.
			return super().get_valuation_rate_for_return_entry(return_against)

		source = frappe.db.get_value("Subcontracting Receipt Item", {
			"parent": return_against, "name": detail, "docstatus": 1, "item_code": self.item_code,
		}, ["serial_and_batch_bundle", "rejected_serial_and_batch_bundle", "rejected_warehouse"], as_dict=True)
		if not source:
			frappe.throw(frappe._("Select a matching submitted subcontract receipt line."))
		bundle = (source.rejected_serial_and_batch_bundle if self.warehouse == source.rejected_warehouse
			else source.serial_and_batch_bundle)
		if not bundle:
			return super().get_valuation_rate_for_return_entry(return_against)
		entries = frappe.get_all("Serial and Batch Entry", filters={"parent": bundle, "docstatus": 1},
			fields=["serial_no", "batch_no", "incoming_rate"])
		return {
			"serial_nos": {row.serial_no: row.incoming_rate for row in entries if row.serial_no},
			"batches": {row.batch_no: row.incoming_rate for row in entries if row.batch_no},
		}
