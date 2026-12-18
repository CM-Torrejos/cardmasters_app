"""Live production balances in stock units. Never match two lines by item code alone."""
import json
from dataclasses import dataclass, field

import frappe
from frappe import _
from frappe.utils import flt


ARCHIVED = ("Closed", "Stopped")


def normalize(value):
    return (value or "").replace("\r\n", "\n").replace("\r", "\n").strip()


def matches(item, wo):
    return (item and item.name == wo.sales_order_item and item.parent == wo.sales_order
            and item.item_code == wo.production_item and item.stock_uom == wo.stock_uom
            and not wo.product_bundle_item)


@dataclass
class Balance:
    ordered: float
    allocation: float = 0
    manufactured: float = 0
    archived_output: float = 0
    coverage: float = 0
    ambiguous: bool = False
    allocations: dict = field(default_factory=dict)
    output: dict = field(default_factory=dict)

    def add(self, wo, made):
        if wo.custom_production_type == "Backjob":
            return
        planned = 0 if wo.docstatus == 2 or wo.status in ARCHIVED else flt(wo.qty)
        if wo.docstatus == 2 and not made:
            return
        self.allocations[wo.name] = planned
        self.output[wo.name] = made
        self.allocation += planned
        self.manufactured += made
        if wo.docstatus == 2 or wo.status in ARCHIVED:
            self.archived_output += made
        # Output already covered by its own WO must not be subtracted twice.
        self.coverage += max(planned, made)

    @property
    def minimum(self):
        return max(self.allocation, self.manufactured)

    @property
    def remaining(self):
        return max(0, flt(self.ordered - self.coverage, 9))

    def summary(self):
        return dict(ordered=self.ordered, allocation=flt(self.allocation, 9), manufactured=flt(self.manufactured, 9),
                    archived_output=flt(self.archived_output, 9), remaining=self.remaining,
                    minimum=flt(self.minimum, 9), ambiguous=self.ambiguous)


def load_balances(items, lock=False):
    """Caller authorizes the SO. Never filter validation totals by the editor's WO permissions."""
    rows = {i.name: i for i in items}
    balances = {k: Balance(flt(i.stock_qty)) for k, i in rows.items()}
    if not rows:
        return balances
    suffix = " FOR UPDATE" if lock else ""
    orders = frappe.db.sql(
        """SELECT name, sales_order, sales_order_item, production_item, stock_uom, product_bundle_item,
                  qty, status, docstatus, custom_production_type
           FROM `tabWork Order` WHERE sales_order_item IN %s""" + suffix,
        (tuple(rows),), as_dict=True)
    output = {}
    if orders:
        entries = frappe.db.sql(
            """SELECT work_order, fg_completed_qty, process_loss_qty FROM `tabStock Entry`
               WHERE work_order IN %s AND docstatus=1 AND purpose='Manufacture'""" + suffix,
            (tuple(w.name for w in orders),), as_dict=True)
        for e in entries:
            output[e.work_order] = output.get(e.work_order, 0) + flt(e.fg_completed_qty) - flt(e.process_loss_qty)
    for wo in orders:
        made = output.get(wo.name, 0)
        if wo.custom_production_type == "Backjob" or (wo.docstatus == 2 and not made):
            continue
        balance = balances[wo.sales_order_item]
        if not matches(rows[wo.sales_order_item], wo):
            balance.ambiguous = True
            continue
        balance.add(wo, made)
    return balances


def validate_change(item, balance, new_qty, replaced=False):
    old = balance.ordered
    if balance.ambiguous and (replaced or flt(new_qty - old, 9)):
        frappe.throw(_("Row {0} has inconsistent Work Order links. Review them before changing quantity or item.").format(item.idx))
    if replaced and (balance.allocation or balance.manufactured):
        frappe.throw(_("Row {0} has allocated or manufactured units. It cannot be removed or replaced.").format(item.idx))
    if flt(new_qty - min(old, balance.minimum), 9) < 0:
        frappe.throw(_("Row {0} would put more units over the order limit. Ordered {1}, proposed {2}, allocated {3}, manufactured {4} (stock units).")
                     .format(item.idx, old, new_qty, balance.allocation, balance.manufactured))
    return flt(balance.minimum - new_qty, 9) > 0


@frappe.whitelist()
def update_child_qty_rate(parent_doctype, trans_items, parent_doctype_name, child_docname="items"):
    if parent_doctype == "Sales Order":
        from cardmasters_app.cardmasters_app.services.sales_order_updates import check_direct
        check_direct(parent_doctype_name)
    return _update_child_qty_rate(parent_doctype, trans_items, parent_doctype_name, child_docname)


def _update_child_qty_rate(parent_doctype, trans_items, parent_doctype_name, child_docname="items"):
    """Validate ERPNext's final converted quantities before the request transaction can commit."""
    from erpnext.controllers.accounts_controller import update_child_qty_rate as update

    args = (parent_doctype, trans_items, parent_doctype_name, child_docname)
    if parent_doctype == "Purchase Order":
        from .procurement_balance import capture, compare
        from .procurement_source import validate_order_increases

        # Native Update Items writes child rows before saving the submitted parent.
        before = frappe.get_doc(parent_doctype, parent_doctype_name, for_update=True)
        before.check_permission("write")
        capture(before)
        result = update(*args)
        validate_order_increases(before, frappe.get_doc(parent_doctype, parent_doctype_name))
        compare(before)
        return result
    if parent_doctype != "Sales Order":
        return update(*args)
    order = frappe.get_doc("Sales Order", parent_doctype_name, for_update=True)
    order.check_permission("write")
    balances = load_balances(order.items, lock=True)
    existing = {i.name: i for i in order.items}
    submitted = {}
    for row in json.loads(trans_items):
        key = row.get("docname")
        if not key:
            continue
        if key not in existing or key in submitted:
            frappe.throw(_("Invalid or repeated Sales Order row. Reload the order and retry."))
        submitted[key] = row
    for key, item in existing.items():
        row = submitted.get(key)
        if not row or row.get("item_code") != item.item_code:
            validate_change(item, balances[key], 0, replaced=True)
        elif row.get("uom") == item.uom and flt(row.get("conversion_factor")) == flt(item.conversion_factor):
            # Fail early for ordinary edits. ERPNext resolves changed units before the final check.
            if flt(row.get("qty")) != flt(item.qty):
                validate_change(item, balances[key], flt(row.get("qty")) * flt(item.conversion_factor))
    result = update(*args)
    current = frappe.get_doc("Sales Order", order.name, for_update=True)
    after = {i.name: i for i in current.items}
    warnings = []
    for item in order.items:
        row = after.get(item.name)
        replaced = not row or row.item_code != item.item_code or row.stock_uom != item.stock_uom
        if validate_change(item, balances[item.name], flt(row.stock_qty) if row else 0, replaced):
            warnings.append(str(item.idx))
    from .procurement_balance import warn_reduced_demand
    warn_reduced_demand(order, current)
    if warnings:
        frappe.msgprint(_("Existing production exceeds ordered quantity on original rows {0}. Review the linked Work Orders.")
                        .format(", ".join(warnings)), indicator="orange")
    return result


def validate_allocation(doc, qty):
    if not doc.sales_order_item or not doc.sales_order or doc.custom_production_type == "Backjob":
        return
    item = frappe.db.get_value("Sales Order Item", doc.sales_order_item,
                               ["name", "parent", "item_code", "stock_uom", "stock_qty", "idx"],
                               as_dict=True, for_update=True)
    if not doc.stock_uom and doc.is_new():
        doc.stock_uom = frappe.get_cached_value("Item", doc.production_item, "stock_uom")
    if not matches(item, doc):
        frappe.throw(_("Review the Sales Order row, production item and stock unit before changing allocation."))
    balance = load_balances([item], lock=True)[item.name]
    old = balance.allocations.get(doc.name, 0)
    proposed = 0 if doc.status in ARCHIVED else flt(qty)
    if proposed <= old:
        return
    if balance.ambiguous:
        frappe.throw(_("Review inconsistent Work Order links before increasing allocation."))
    other = balance.coverage - max(old, balance.output.get(doc.name, 0))
    limit = max(old, balance.output.get(doc.name, 0), balance.ordered - other)
    if flt(proposed - limit, 9) > 0 or flt(balance.allocation - old + proposed - balance.ordered, 9) > 0:
        frappe.throw(_("Row {0} has {1} ordered, {2} allocated and {3} manufactured. Only {4} additional stock units need Work Orders.")
                     .format(item.idx, balance.ordered, balance.allocation, balance.manufactured, balance.remaining))


@frappe.whitelist()
def get_work_order_items(sales_order, for_raw_material_request=0):
    from erpnext.selling.doctype.sales_order.sales_order import get_work_order_items as standard
    order = frappe.get_doc("Sales Order", sales_order)
    order.check_permission("read")
    if frappe.utils.cint(for_raw_material_request):
        return standard(sales_order, 1)
    # Ask ERPNext for the full eligible list, including rows it would hide due to stopped WOs.
    rows = standard(sales_order, 1)
    balances = load_balances(order.items)
    packed = {r["name"]: r for r in standard(sales_order)} if order.packed_items else {}
    result = []
    for row in rows:
        balance = balances.get(row["name"])
        if not balance:
            if row["name"] in packed:
                result.append(packed[row["name"]])
        elif balance.ambiguous:
            frappe.msgprint(_("Skipped a row with inconsistent Work Order links. Review production details."), indicator="orange")
        elif balance.remaining:
            result.append(dict(row, pending_qty=balance.remaining, required_qty=0))
    return result
