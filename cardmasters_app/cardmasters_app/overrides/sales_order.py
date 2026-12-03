import frappe

from erpnext.selling.doctype.sales_order.sales_order import SalesOrder

from cardmasters_app.cardmasters_app.services.outstanding_balance import refresh_sales_order_amounts
from cardmasters_app.cardmasters_app.services.sales_order_customer import ELIGIBLE, HISTORY_FIELD


class CustomSalesOrder(SalesOrder):
    def db_insert(self, ignore_if_duplicate=False):
        # Only orders observed from creation have verifiable downstream history.
        self.set(HISTORY_FIELD, ELIGIBLE)
        return super().db_insert(ignore_if_duplicate=ignore_if_duplicate)

    def db_update(self):
        if self.meta.has_field(HISTORY_FIELD) and not self.is_new():
            # A stale form or a nested submit hook must never clear a recorded lock.
            self.custom_customer_edit_history = frappe.db.get_value(
                self.doctype, self.name, HISTORY_FIELD, for_update=True
            )
        return super().db_update()

    def update_status(self, status):
        super().update_status(status)
        refresh_sales_order_amounts(self.name)
