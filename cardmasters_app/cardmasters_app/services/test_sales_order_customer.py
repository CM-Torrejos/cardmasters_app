from unittest import TestCase

import frappe

from cardmasters_app.cardmasters_app.services.sales_order_customer import (
    ELIGIBLE,
    HISTORY_FIELD,
    customer_edit_status,
    linked_orders,
)


class TestSalesOrderCustomerHistory(TestCase):
    def setUp(self):
        frappe.db.savepoint("customer_edit_history")
        self.addCleanup(frappe.db.rollback, save_point="customer_edit_history")
        self.order = frappe.new_doc("Sales Order")
        self.order.name = "SO-test-" + frappe.generate_hash(length=10)
        self.order.db_insert()

    def test_lock_survives_removing_payment_reference_and_stale_order_save(self):
        payment = frappe.new_doc("Payment Entry")
        payment.name = "PE-test"
        payment.append("references", {"reference_doctype": "Sales Order", "reference_name": self.order.name})
        payment.run_method("on_change")
        payment.set("references", [])
        payment.run_method("on_change")
        self.order.set(HISTORY_FIELD, ELIGIBLE)
        self.order.db_update()
        self.assertTrue(customer_edit_status(self.order.name)["locked"])
        self.assertEqual(self.order.get(HISTORY_FIELD), "Payment Entry PE-test")

    def test_exceptions_and_indirect_batch_usage(self):
        card = frappe.new_doc("Artist Card")
        card.sales_order = self.order.name
        card.run_method("on_change")
        batch = frappe.new_doc("Batch")
        batch.name = "Batch-test-" + frappe.generate_hash(length=10)
        batch.custom_sales_order = self.order.name
        batch.db_insert()
        batch.run_method("on_change")
        self.assertFalse(customer_edit_status(self.order.name)["locked"])
        movement = frappe.new_doc("Stock Entry")
        movement.append("items", {"batch_no": batch.name})
        self.assertEqual(linked_orders(movement), {self.order.name})
        movement.run_method("on_change")
        self.assertTrue(customer_edit_status(self.order.name)["locked"])

    def test_update_requests_do_not_lock_customer_corrections(self):
        request = frappe.new_doc("Sales Order Update Request")
        request.sales_order = self.order.name
        for event in ("on_change", "on_trash"):
            request.run_method(event)
            self.assertFalse(customer_edit_status(self.order.name)["locked"])

    def test_missing_historical_evidence_is_locked(self):
        frappe.db.set_value("Sales Order", self.order.name, HISTORY_FIELD, None)
        self.assertTrue(customer_edit_status(self.order.name)["locked"])
