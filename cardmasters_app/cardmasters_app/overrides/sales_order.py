from erpnext.selling.doctype.sales_order.sales_order import SalesOrder

from cardmasters_app.cardmasters_app.services.outstanding_balance import refresh_sales_order_amounts


class CustomSalesOrder(SalesOrder):
    def update_status(self, status):
        super().update_status(status)
        refresh_sales_order_amounts(self.name)
