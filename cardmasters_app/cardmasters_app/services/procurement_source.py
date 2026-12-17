"""Resolve purchase attribution and the exact demand line for generic retail items."""

import frappe
from frappe import _

INACTIVE_STATUSES = ("Closed", "Stopped", "On Hold")
SOURCE_FIELDS = ("sales_order", "sales_order_item", "material_request", "material_request_item")


def is_retail(item_code):
	return bool(item_code and frappe.get_cached_value("Item", item_code, "custom_procurement_service_item"))


def check_document(doc, company, *, existing=False):
	doc.check_permission("read")
	if doc.company != company or doc.docstatus != 1:
		frappe.throw(_("Select a submitted {0} from the same company.").format(_(doc.doctype)))
	if not existing and doc.status in INACTIVE_STATUSES:
		frappe.throw(_("{0} is {1} and unavailable for new procurement.").format(doc.name, _(doc.status)))


def matching_lines(source, item_code):
	"""Keep repeated codes separate, even if only one still needs purchasing."""
	return [line for line in source.items if line.item_code == item_code]


def _line(source, detail, row, *, infer=False):
	lines = matching_lines(source, row.item_code)
	if detail:
		lines = [line for line in lines if line.name == detail]
	if not lines:
		frappe.throw(_("Row {0}: No matching item on {1}.").format(row.idx, source.name))
	if len(lines) != 1 or not (detail or infer):
		frappe.throw(_("Row {0}: Select the exact item on {1} using Get Items From.").format(row.idx, source.name))
	return lines[0]


def _inherit(row, source, fields):
	for field in fields:
		if row.get(field) and row.get(field) != source.get(field):
			frappe.throw(_("Row {0}: {1} conflicts with the source row.").format(row.idx, _(row.meta.get_label(field))))
		row.set(field, source.get(field))


class ProcurementSources:
	"""Cache authorized source documents only for this transaction."""

	def __init__(self, company):
		self.company = company
		self.documents = {}

	def document(self, doctype, name, *, existing=False):
		if not name:
			frappe.throw(_("A {0} reference is required.").format(_(doctype)))
		key = (doctype, name, existing)
		if key not in self.documents:
			doc = frappe.get_doc(doctype, name)
			check_document(doc, self.company, existing=existing)
			self.documents[key] = doc
		return self.documents[key]

	def resolve(self, row, *, retail, existing=False, infer=True):
		"""Return the retail identity. Ordinary material links can be attribution only."""
		can_infer = retail and infer and not existing
		request_line = None
		if row.material_request or row.material_request_item:
			mr = self.document("Material Request", row.material_request, existing=existing)
			if mr.material_request_type == "Manufacture":
				# Canvas bought to make tote bags must never fulfill the tote bag line.
				if retail or row.material_request_item:
					frappe.throw(_("Row {0}: A Manufacture request can only reference supporting materials.").format(row.idx))
			elif mr.material_request_type == "Purchase":
				request_line = _line(mr, row.material_request_item, row, infer=can_infer)
				row.material_request_item = request_line.name
				if retail or request_line.sales_order_item or request_line.sales_order:
					_inherit(row, request_line, ("sales_order", "sales_order_item"))
			else:
				frappe.throw(_("Row {0}: Select a Purchase or Manufacture request.").format(row.idx))

		if row.sales_order or row.sales_order_item:
			so = self.document("Sales Order", row.sales_order, existing=existing)
			if retail or row.sales_order_item:
				line = _line(so, row.sales_order_item, row, infer=can_infer and not request_line)
				row.sales_order_item = line.name
				if retail:
					return line
		if retail and not request_line:
			frappe.throw(_("Row {0}: Select a Sales Order or Purchase request for this item.").format(row.idx))
		return request_line

	def delivery(self, row):
		so = self.document("Sales Order", row.against_sales_order, existing=True)
		return _line(so, row.so_detail, row)

	def receipt(self, doc, row, *, retail):
		"""A PO receipt consumes an existing commitment. A return reverses a receipt."""
		if doc.is_return:
			if not retail and not row.purchase_receipt_item:
				return
			receipt = self.document("Purchase Receipt", doc.return_against, existing=True)
			if receipt.is_return:
				frappe.throw(_("Select the original Purchase Receipt."))
			original = _line(receipt, row.purchase_receipt_item, row)
			_inherit(row, original, SOURCE_FIELDS + ("purchase_order", "purchase_order_item"))
			return original

		from_po = bool(row.purchase_order or row.purchase_order_item)
		if from_po:
			po = self.document("Purchase Order", row.purchase_order)
			original = _line(po, row.purchase_order_item, row)
			_inherit(row, original, SOURCE_FIELDS)
		return self.resolve(row, retail=retail, existing=from_po)


def validate_request_items(doc, method=None):
	if doc.material_request_type not in ("Purchase", "Manufacture"):
		return
	sources = ProcurementSources(doc.company)
	for row in doc.items:
		if not is_retail(row.item_code):
			continue
		if doc.material_request_type == "Manufacture":
			frappe.throw(_("Row {0}: Use a Purchase request for procurement service items.").format(row.idx))
		if row.sales_order or row.sales_order_item:
			# Standalone Purchase requests own their identity. Combining with an SO needs an explicit link.
			so = sources.document("Sales Order", row.sales_order, existing=method == "before_update_after_submit")
			_line(so, row.sales_order_item, row)


def validate_purchase_order(doc, method=None):
	sources = ProcurementSources(doc.company)
	for row in doc.items:
		sources.resolve(row, retail=is_retail(row.item_code))


def validate_order_increases(before, after):
	"""Apply new-purchase eligibility only to new or increased commitments."""
	previous = {row.name: row.stock_qty for row in before.items}
	sources = ProcurementSources(after.company)
	for row in after.items:
		if row.name not in previous or row.stock_qty > previous[row.name]:
			sources.resolve(row, retail=is_retail(row.item_code), infer=False)
