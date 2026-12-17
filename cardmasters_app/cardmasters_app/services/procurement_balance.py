"""Advisory retail balances in stock units. No counters are persisted on demand rows."""

from collections import defaultdict
from dataclasses import dataclass, field, replace
from html import escape

import frappe
from frappe import _
from frappe.utils import flt

from .procurement_source import is_retail


@dataclass
class Balance:
	required: float
	source: str
	idx: int
	uom: str
	particulars: str = ""
	received: float = 0
	orders: dict = field(default_factory=dict)

	@property
	def committed(self):
		return flt(sum(self.orders.values()), 9)

	@property
	def remaining(self):
		return flt(self.required - self.received - self.committed, 9)

	@property
	def available(self):
		return max(0, self.remaining)

	@property
	def excess(self):
		return max(0, -self.remaining)


def source_key(row):
	"""An explicitly linked Purchase MR shares its Sales Order line’s demand."""
	if row.doctype == "Sales Order Item":
		return ("Sales Order Item", row.name)
	if row.sales_order_item:
		return ("Sales Order Item", row.sales_order_item)
	if row.doctype == "Material Request Item":
		return ("Material Request Item", row.name)
	if row.material_request_item:
		return ("Material Request Item", row.material_request_item)


def retail_keys(rows):
	return {key for row in rows if is_retail(row.item_code) and (key := source_key(row))}


def load_balances(keys):
	"""Read submitted rows only. Each purchase line belongs to exactly one source."""
	result = {}
	for dt, link in (("Sales Order Item", "sales_order_item"), ("Material Request Item", "material_request_item")):
		names = [name for kind, name in keys if kind == dt]
		if not names:
			continue
		for row in frappe.get_all(
			dt, filters={"name": ["in", names], "docstatus": 1, "parentfield": "items"},
			fields=["name", "parent", "idx", "stock_qty", "stock_uom", "custom_particulars"],
		):
			result[dt, row.name] = Balance(
				flt(row.stock_qty), row.parent, row.idx, row.stock_uom, row.custom_particulars or ""
			)

		# The column names come from the fixed pair above. A linked MR is never counted again.
		independent = "AND COALESCE(i.sales_order_item, '') = ''" if dt == "Material Request Item" else ""
		# Rejected-only returns leave accepted stock unchanged. In ERPNext 15.115.0,
		# returning 2 rejected units first on a Purchase Receipt line with 8 accepted
		# left 8 in the ledger, but returning all 8 raised StockOverReturnError
		# ("Cannot return more than 6.0"). ERPNext deducted the rejected return from
		# the accepted quantity when calculating the return limit.
		# Rare in practice. Keep native safeguards. If this recurs, check the installed
		# controllers/sales_and_purchase_return.py mapping and validation for separate
		# accepted and rejected totals per purchase_receipt_item before adding a workaround.
		for row in frappe.db.sql(f"""
			SELECT i.{link} AS detail, SUM(i.stock_qty) AS accepted
			FROM `tabPurchase Receipt Item` i
			JOIN `tabPurchase Receipt` p ON p.name = i.parent
			WHERE i.docstatus = 1 AND p.docstatus = 1 AND i.parentfield = 'items'
				AND i.{link} IN %(names)s {independent}
				AND NOT (p.is_return = 1 AND COALESCE(i.return_qty_from_rejected_warehouse, 0) = 1)
			GROUP BY i.{link}
		""", {"names": names}, as_dict=True):
			if balance := result.get((dt, row.detail)):
				balance.received = flt(row.accepted)

		# ERPNext receives against each PO row in purchase UOM, including rejected goods.
		# Clamp each line separately so over-receipt cannot release a different commitment.
		for row in frappe.db.sql(f"""
			SELECT i.{link} AS detail, i.parent,
				SUM(GREATEST(0, i.qty - COALESCE(i.received_qty, 0)) * i.conversion_factor) AS outstanding
			FROM `tabPurchase Order Item` i
			JOIN `tabPurchase Order` p ON p.name = i.parent
			WHERE i.docstatus = 1 AND p.docstatus = 1 AND i.parentfield = 'items'
				AND p.status NOT IN ('Closed', 'Cancelled') AND i.{link} IN %(names)s {independent}
			GROUP BY i.{link}, i.parent
		""", {"names": names}, as_dict=True):
			if row.outstanding and (balance := result.get((dt, row.detail))):
				balance.orders[row.parent] = flt(row.outstanding)
	return result


def suggestions(source):
	"""Allocate each demand balance once even across several MR rows for one SO line."""
	balances = load_balances(retail_keys(source.items))
	remaining = {key: value.available for key, value in balances.items()}
	result = {}
	for row in source.items:
		if not is_retail(row.item_code):
			continue
		key = source_key(row)
		qty = remaining.get(key, 0)
		if row.doctype == "Material Request Item" and row.sales_order_item:
			qty = min(qty, max(0, flt(row.stock_qty) - flt(row.ordered_qty)))
		result[row.name] = qty
		remaining[key] = flt(remaining.get(key, 0) - qty, 9)
	return result


def warn_increases(before, after, current_order=None):
	changes = [
		balance for key, balance in after.items()
		if balance.excess > (before[key].excess if key in before else 0)
	]
	if not changes:
		return

	names = {name for balance in changes for name in balance.orders if name and name != current_order}
	visible = set()
	if names and frappe.has_permission("Purchase Order", "read"):
		visible = set(frappe.get_list("Purchase Order", filters={"name": ["in", list(names)]},
			pluck="name", limit_page_length=0))

	lines = []
	for balance in changes:
		orders = ", ".join(sorted(visible.intersection(balance.orders)))
		lines.append(_("{0} row {1} ({2}) requires {3}, accepted {4}, open POs {5}, excess {6} {7}.").format(
			escape(balance.source), balance.idx, escape(balance.particulars),
			balance.required, balance.received, balance.committed, balance.excess, escape(balance.uom),
		) + (" " + escape(orders) if orders else ""))
	message = "<br>".join(lines)
	# A single request may insert a draft and immediately submit it.
	if not any(entry.get("message") == message for entry in frappe.local.message_log):
		frappe.msgprint(message, title=_("Procurement exceeds demand"), indicator="orange")


# Purchase Order / Purchase Receipt submission — "Deadlock Occurred"
# MariaDB 1020 (frappe.QueryDeadlockError, "Record has changed since last read")
# was reproduced with synchronized submissions, including ordinary raw materials.
# ERPNext writes shared tabItem (update_last_purchase_rate) and tabBin records
# even across different Sales Orders. NRM-01 simply shares one item across jobs.
# Production frequency is unknown. Keep manual retry unless incidents justify
# automation. A retry must restart the whole rolled-back submission from an
# unchanged draft, including these balance checks. Never retry just the SQL
# statement or disable snapshot protection. Before automating a single retry,
# verify rollback, draft version, permissions and any external side effects.
def capture(doc, method=None):
	"""Read before submission/cancellation. Draft rows have no effect on posted balances."""
	doc.flags.procurement_before = load_balances(retail_keys(doc.items))


def compare(doc, method=None):
	# Read after ERPNext updates received_qty, including returns, reversals and over-receipts.
	before = doc.flags.pop("procurement_before", None)
	if before:
		warn_increases(before, load_balances(before), doc.name if doc.doctype == "Purchase Order" else None)


def warn_draft(doc, method=None):
	"""Preview independent purchases together. Native PO receipts are checked on posting."""
	def quantities(draft):
		totals = defaultdict(float)
		if draft and not draft.get("is_return"):
			for row in draft.items:
				if row.get("purchase_order_item") or not is_retail(row.item_code):
					continue
				totals[source_key(row)] += flt(row.stock_qty)
		return totals

	previous = quantities(doc.get_doc_before_save())
	current = quantities(doc)
	before = load_balances({key for key, qty in current.items() if key and qty > previous[key]})
	warn_increases(before, project(before, current, doc.doctype))


def project(before, quantities, doctype):
	after = {}
	for key, balance in before.items():
		qty = quantities[key]
		if doctype == "Purchase Order":
			after[key] = replace(balance, orders={**balance.orders, None: qty})
		else:
			after[key] = replace(balance, received=balance.received + qty)
	return after


def warn_reduced_demand(previous, current):
	"""A refund may reduce demand while the purchased goods stay in inventory."""
	old = {row.name: row.stock_qty for row in previous.items}
	reduced = [
		row for row in current.items
		if row.name in old and row.stock_qty < old[row.name]
		and not (row.doctype == "Material Request Item" and row.sales_order_item)
	]
	after = load_balances(retail_keys(reduced))
	before = {key: replace(balance, required=old[key[1]]) for key, balance in after.items() if key[1] in old}
	warn_increases(before, {key: after[key] for key in before})


def request_updated(doc, method=None):
	if doc.material_request_type == "Purchase" and doc.get_doc_before_save():
		warn_reduced_demand(doc.get_doc_before_save(), doc)


def order_reopened(doc, method=None):
	# The native status action uses db_set twice. Only the first transition from Closed adds demand.
	previous = doc.get_doc_before_save()
	if (doc.docstatus == 1 and previous and previous.status == "Closed"
			and doc.status != "Closed" and not doc.flags.get("procurement_reopened")):
		doc.flags.procurement_reopened = True
		after = load_balances(retail_keys(doc.items))
		before = {
			key: replace(balance, orders={po: qty for po, qty in balance.orders.items() if po != doc.name})
			for key, balance in after.items()
		}
		warn_increases(before, after)
