import frappe
from erpnext.manufacturing.doctype.work_order.work_order import WorkOrder
from frappe.utils import cint, flt

class CustomWorkOrder(WorkOrder):
    def validate_work_order_against_so(self):
        if not self.sales_order_item or self.product_bundle_item or self.production_plan_sub_assembly_item:
            return super().validate_work_order_against_so()
        from cardmasters_app.cardmasters_app.services.production_balance import validate_allocation
        validate_allocation(self, self.qty)

    def set_work_order_operations(self):
        super().set_work_order_operations()
        for row in self.operations:
            row.is_subcontracting_operation, row.is_delegation_operation = frappe.get_cached_value(
                "Operation", row.operation, ["is_subcontracting_operation", "is_delegation_operation"]
            )

    def create_job_card(self):
        if cint(frappe.db.get_single_value("Cardmasters Settings", "disable_job_cards")):
            return

        super().create_job_card()

    def update_work_order_qty_in_so(self):
        if not self.sales_order and not self.sales_order_item:
            return

        total_bundle_qty = 1
        if self.product_bundle_item:
            total_bundle_qty = frappe.db.sql(
                """ select sum(qty) from
                `tabProduct Bundle Item` where parent = %s""",
                (frappe.db.escape(self.product_bundle_item)),
            )[0][0]

            if not total_bundle_qty:
                # product bundle is 0 (product bundle allows 0 qty for items)
                total_bundle_qty = 1

        cond = "product_bundle_item = %s" if self.product_bundle_item else "sales_order_item = %s"

        qty = frappe.db.sql(
            f""" select sum(qty) from
            `tabWork Order` where sales_order = %s and docstatus = 1 and status <> 'Closed' and {cond}
            """,
            (self.sales_order, (self.product_bundle_item or self.sales_order_item)),
            as_list=1,
        )

        work_order_qty = qty[0][0] if qty and qty[0][0] else 0
        frappe.db.set_value(
            "Sales Order Item",
            self.sales_order_item,
            "work_order_qty",
            flt(work_order_qty / total_bundle_qty, 2),
        )
