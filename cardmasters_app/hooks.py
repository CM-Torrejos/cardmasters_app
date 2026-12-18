app_name = "cardmasters_app"
app_title = "Cardmasters App"
app_publisher = "Shan Torrejos"
app_description = "Contains custom DocTypes and customizations for native DocTypes."
app_email = "storrejos@cardmastersph.com"
app_license = "mit"

# Hydrate specific settings and configurations to JS session boot
boot_session = "cardmasters_app.boot.boot_session"

after_install = [
    "cardmasters_app.cardmasters_app.patches.index_work_order_sales_item.execute",
    "cardmasters_app.cardmasters_app.services.sales_order_customer.ensure_history_field",
    "cardmasters_app.cardmasters_app.patches.add_workspace_card_filters.execute",
    "cardmasters_app.cardmasters_app.patches.add_soa_templates.execute",
    "cardmasters_app.cardmasters_app.patches.add_sales_order_soa_template.execute",
]

# Fixtures to export custom fields, workflow structures, property setters, and workspaces
fixtures = [
    {
        "doctype": "Custom Field",
        "sync_on_migrate": True,
        "filters": [["is_system_generated", "=", 0]]
    },
    {
        "doctype": "Property Setter",
        "sync_on_migrate": True,
        "filters": [["is_system_generated", "=", 0]]
    },
    {
        "doctype": "Workflow State", 
        "sync_on_migrate": True
    },
    {
        "doctype": "Workflow Action Master",
        "sync_on_migrate": True
    },
    {
        "doctype": "Workspace",
        "sync_on_migrate": True
    }
]

# Client Scripts mapping per DocType
doctype_js = {
    "Subcontracting Order": "public/js/subcontracting_order.js",
    "Purchase Order": ["public/js/procurement_items.js", "public/js/purchase_order.js"],
    "Process Statement Of Accounts": "public/js/process_statement_of_accounts.js",
    "Customer": "public/js/customer.js",
    "Sales Order": [
        "public/js/procurement_dashboard.js",
        "public/js/production_review.js",
        "public/js/sales_order/installation.js",
        "public/js/sales_order/updates.js",
        "public/js/sales_order_refactored.js", # SO client validations, edits, and discrepancy warning logic
        "public/js/sales_order/delivery_backlog.js"
    ],
    "Quotation": "public/js/quotation.js",
    "Job Card": [
        "public/js/job_card/remove_assign_job_to_employee.js" # Remove employee assignment restrictions
    ],
    "Work Order": [
        "public/js/procurement_dashboard.js",
        "public/js/production_review.js",
        "public/js/work_order/installation.js",
        "public/js/work_order.js", # Controlled qty edit form
        "public/js/work_order/operation_progress.js", # Submitted operation Progress dropdown
        "public/js/work_order/skip_material_transfer.js" # Quick action to skip transfers
    ],
    "Petty Cash Request": "public/js/petty_cash_request.js",
    "Stock Entry": "public/js/stock_entry.js",
    "Delivery Note": "public/js/delivery_note.js",
    "Purchase Invoice": "public/js/purchase_invoice.js",
    "Payment Entry": "public/js/payment_entry.js", # Payment reversal out-of-period trigger button
    "Sales Invoice": "public/js/sales_invoice.js",
    "Credit Memo": "public/js/credit_memo.js",
    "Material Request": ["public/js/procurement_dashboard.js", "public/js/material_request.js"],
    "Journal Entry": "public/js/journal_entry.js",
    "Purchase Receipt": ["public/js/procurement_items.js", "public/js/purchase_receipt.js"],
    "Employee": "public/js/employee.js"
}

# Override core classes for custom calculations and accounting entry injections
override_doctype_class = {
    "Sales Order": "cardmasters_app.cardmasters_app.overrides.sales_order.CustomSalesOrder",
    "Scheduled Job Type": "cardmasters_app.cardmasters_app.overrides.scheduled_job_type.CustomScheduledJobType",
    "Workspace": "cardmasters_app.cardmasters_app.overrides.workspace.CustomWorkspace",
    "Work Order": "cardmasters_app.cardmasters_app.overrides.work_order.CustomWorkOrder",
    "Subcontracting Receipt": "cardmasters_app.cardmasters_app.overrides.subcontracting_receipt.CustomSubcontractingReceipt",
    "Serial and Batch Bundle": "cardmasters_app.cardmasters_app.overrides.serial_and_batch_bundle.CustomSerialAndBatchBundle",
    "Stock Entry": "cardmasters_app.cardmasters_app.overrides.stock_entry.CustomStockEntry",
    "Payroll Entry": "cardmasters_app.cardmasters_app.overrides.payroll_entry.CustomPayrollEntry"
}

# Global JS files loaded in Desk
app_include_js = [
    "/assets/cardmasters_app/js/comment_image_preview.js",
    "/assets/cardmasters_app/js/notification_badge.js",
    "/assets/cardmasters_app/js/soa_preview.js",
    "/assets/cardmasters_app/js/utils.js",
    "/assets/cardmasters_app/js/grid_row_shrink.js",
    "/assets/cardmasters_app/js/workflow_cancel_confirmation.js",
    "/assets/cardmasters_app/js/workspace_filter_routes.js", # Preserve filter DocTypes in workspace links
    "/assets/cardmasters_app/js/workspace_card_filters.js",
    "/assets/cardmasters_app/js/address_contact_quick_entry_patch.js", # Address patching
    "artist_card_list.bundle.js"
]

# Global CSS files loaded in Desk
app_include_css = [
    "/assets/cardmasters_app/css/notification_badge.css",
    "/assets/cardmasters_app/css/sales_order_grid.css"
]

# Server-side document hooks and handlers
override_doctype_dashboards = {"Work Order": "cardmasters_app.cardmasters_app.services.subcontracting_progress.work_order_dashboard"}

doc_events = {
    "*": {
        "on_change": "cardmasters_app.cardmasters_app.services.sales_order_customer.record_downstream_document",
        "on_trash": "cardmasters_app.cardmasters_app.services.sales_order_customer.record_downstream_document",
    },
    "Batch": {
        "before_cancel": "cardmasters_app.cardmasters_app.event_handlers.subcontracting_order.unlink_batch_from_order_items",
        "on_trash": "cardmasters_app.cardmasters_app.event_handlers.subcontracting_order.unlink_batch_from_order_items",
    },
    "Subcontracting Order": {
        "before_validate": "cardmasters_app.cardmasters_app.services.subcontracting_progress.validate_source_work_order",
        "before_update_after_submit": "cardmasters_app.cardmasters_app.services.subcontracting_progress.validate_source_work_order",
        "before_submit": "cardmasters_app.cardmasters_app.services.subcontracting_progress.lock_work_orders",
        "on_change": "cardmasters_app.cardmasters_app.services.subcontracting_progress.refresh_linked_progress",
        "before_cancel": [
            "cardmasters_app.cardmasters_app.services.subcontracting_progress.lock_work_orders",
            "cardmasters_app.cardmasters_app.event_handlers.subcontracting_order.unlink_order_from_batches",
        ],
        "on_trash": "cardmasters_app.cardmasters_app.event_handlers.subcontracting_order.unlink_order_from_batches",
        "validate": "cardmasters_app.cardmasters_app.event_handlers.subcontracting_order.validate_item_batches",
    },
    "Subcontracting Receipt": {
        "before_submit": [
            "cardmasters_app.cardmasters_app.services.subcontracting_progress.lock_work_orders",
            "cardmasters_app.cardmasters_app.services.batch_handler.assign_subcontracting_receipt_batches",
        ],
        "before_cancel": "cardmasters_app.cardmasters_app.services.subcontracting_progress.lock_work_orders",
        "on_submit": "cardmasters_app.cardmasters_app.services.subcontracting_progress.refresh_linked_progress",
        "on_cancel": "cardmasters_app.cardmasters_app.services.subcontracting_progress.refresh_linked_progress",
    },
    "Purchase Order": {
        "before_submit": [
            "cardmasters_app.cardmasters_app.services.subcontracting_progress.lock_work_orders",
            "cardmasters_app.cardmasters_app.services.procurement_balance.capture",
        ],
        "on_submit": "cardmasters_app.cardmasters_app.services.procurement_balance.compare",
        "before_cancel": [
            "cardmasters_app.cardmasters_app.services.subcontracting_progress.lock_work_orders",
            "cardmasters_app.cardmasters_app.services.procurement_balance.capture",
        ],
        "on_cancel": "cardmasters_app.cardmasters_app.services.procurement_balance.compare",
        "before_update_after_submit": "cardmasters_app.cardmasters_app.services.subcontracting_progress.validate_source_work_order",
        "before_mapping": "cardmasters_app.cardmasters_app.services.procurement_items.apply_order_suggestions",
        "before_save": "cardmasters_app.cardmasters_app.services.procurement_balance.warn_draft",
        "on_change": [
            "cardmasters_app.cardmasters_app.services.subcontracting_progress.refresh_linked_progress",
            "cardmasters_app.cardmasters_app.services.procurement_balance.order_reopened",
        ],
        "before_validate": [
            "cardmasters_app.cardmasters_app.services.subcontracting_progress.validate_source_work_order",
            "cardmasters_app.cardmasters_app.event_handlers.purchase_order.apply_work_order_source",
            "cardmasters_app.cardmasters_app.event_handlers.purchase_order.apply_subcontracting_settings",
            "cardmasters_app.cardmasters_app.services.procurement_source.validate_purchase_order",
        ],
    },
    "Process Statement Of Accounts": {
        "validate": "cardmasters_app.cardmasters_app.services.soa_templates.validate_statement"
    },
    "Item": {
        "before_insert": "cardmasters_app.cardmasters_app.event_handlers.item.apply_accounting_defaults",
        "after_insert": "cardmasters_app.cardmasters_app.event_handlers.item.create_company_boms"
    },
    "Petty Cash Voucher": {
        "after_submit": "cardmasters_app.cardmasters_app.event_handlers.petty_cash_voucher.update_pcr_onpcv"
    },
    "Operation": {"validate": "cardmasters_app.cardmasters_app.services.delegation_progress.validate_operation"},
    "Work Order": {
        "before_validate": "cardmasters_app.cardmasters_app.services.delegation_progress.inherit_request",
        "before_insert": [
            "cardmasters_app.cardmasters_app.services.delivery_schedule.set_work_order_delivery",
            "cardmasters_app.cardmasters_app.event_handlers.work_order.copy_artist_card_details"
        ],
        "after_insert" : [
            "cardmasters_app.cardmasters_app.event_handlers.work_order.pull_sales_order_details", # Inherit SO info
            "cardmasters_app.cardmasters_app.event_handlers.tag_automation.sync_tags_from_master_on_creation" # Tag copy logic
        ],
        "before_submit" : [
            "cardmasters_app.cardmasters_app.event_handlers.work_order.complete_operations_on_workflow_transition",
            "cardmasters_app.cardmasters_app.services.batch_handler.create_or_assign_work_order_batch", # Create/link SO Item batch on submission
            "cardmasters_app.cardmasters_app.event_handlers.work_order.sales_order_state_transition" # Transition SO state to "Begin Production" 
        ],
        "before_update_after_submit": [
            "cardmasters_app.cardmasters_app.services.installation.validate_work_order",
            "cardmasters_app.cardmasters_app.services.delegation_progress.apply_progress",
            "cardmasters_app.cardmasters_app.services.subcontracting_progress.apply_received_progress",
            "cardmasters_app.cardmasters_app.event_handlers.work_order.start_production_from_operation_progress",
            "cardmasters_app.cardmasters_app.event_handlers.work_order.revert_production_to_not_started",
            "cardmasters_app.cardmasters_app.event_handlers.work_order.complete_operations_on_workflow_transition"
        ],
        "on_update_after_submit": [
            "cardmasters_app.cardmasters_app.event_handlers.work_order.work_order_workflow_trigger" # Track completed manufacturing progress
        ],
        "on_cancel": [
            "cardmasters_app.cardmasters_app.event_handlers.work_order.work_order_workflow_trigger" # Revert workflow status if cancelled
        ],
        "validate": [
            "cardmasters_app.cardmasters_app.services.installation.validate_work_order",
            "cardmasters_app.cardmasters_app.services.delegation_progress.apply_progress",
            "cardmasters_app.cardmasters_app.services.subcontracting_progress.apply_received_progress",
            "cardmasters_app.cardmasters_app.event_handlers.work_order.validate_so_workflow_state", # Block if parent SO is 'Pending'
            "cardmasters_app.cardmasters_app.services.batch_handler.autofill_work_order_batch_source_fields" # Fill draft batch source fields
        ]
    },
    "Stock Entry": {
        "before_validate": [
            "cardmasters_app.cardmasters_app.api.stock_entry_sources.enforce_source_batches",
            "cardmasters_app.cardmasters_app.event_handlers.stock_entry.apply_material_request_reason_account"
        ],
        "validate": [
            "cardmasters_app.cardmasters_app.doctype.balay.balay.validate_generated_transfer",
            "cardmasters_app.cardmasters_app.services.batch_handler.set_batch_no_for_fg_on_manufacture_entry",
            "cardmasters_app.cardmasters_app.event_handlers.stock_entry.before_save_stock_entry" # Set stock consumption accounts
        ],
        "before_cancel": [
            "cardmasters_app.cardmasters_app.doctype.balay.balay.before_cancel_generated_transfer"
        ],
        "on_submit": [
            "cardmasters_app.cardmasters_app.services.delegation_progress.transfer_changed",
            "cardmasters_app.cardmasters_app.services.installation.sync_manufacture_entry",
            "cardmasters_app.cardmasters_app.api.stock_entry_sources.enforce_source_batches",
            "cardmasters_app.cardmasters_app.services.batch_handler.set_batch_received_date_on_population" # Timestamp batch receive date
        ],
        "on_cancel": [
            "cardmasters_app.cardmasters_app.services.delegation_progress.transfer_changed",
            "cardmasters_app.cardmasters_app.services.installation.sync_manufacture_entry",
            "cardmasters_app.cardmasters_app.doctype.balay.balay.before_cancel_generated_transfer",
            "cardmasters_app.cardmasters_app.api.return_processing.handle_return_processing_stock_entry_cancel" # Reopen returned item processing status when linked entry is cancelled
        ],
        "before_submit": [
            "cardmasters_app.cardmasters_app.api.stock_entry_sources.enforce_source_batches",
            "cardmasters_app.cardmasters_app.services.delegation_progress.validate_transfer",
            "cardmasters_app.cardmasters_app.event_handlers.stock_entry.validate_and_adjust_fg_completed_qty"
        ]
    },
    "Artist Card": {
        "on_cancel": "cardmasters_app.cardmasters_app.event_handlers.artist_card.sync_sales_order_artist_fields",
        "on_update": [
            "cardmasters_app.cardmasters_app.event_handlers.work_order.sync_artist_card_to_work_orders",
            "cardmasters_app.cardmasters_app.event_handlers.artist_card.sync_sales_order_artist_fields",
        ],
        "on_update_after_submit": [
            "cardmasters_app.cardmasters_app.event_handlers.work_order.sync_artist_card_to_work_orders",
            "cardmasters_app.cardmasters_app.event_handlers.artist_card.sync_sales_order_artist_fields",
        ],
        "before_validate": "cardmasters_app.cardmasters_app.services.sales_order_customer.sync_artist_customer",
        "before_update_after_submit": "cardmasters_app.cardmasters_app.services.sales_order_customer.sync_artist_customer",
        "before_save": [
            "cardmasters_app.cardmasters_app.event_handlers.artist_card.calculate_time_difference" # Time evaluation calculation
        ],
        "before_insert": [
            "cardmasters_app.cardmasters_app.event_handlers.artist_card.update_so_workflow_state",
            "cardmasters_app.cardmasters_app.event_handlers.artist_card.validate_submission", # One Artist Card per Sales Order or Material Request
        ],
        "after_insert": [
            "cardmasters_app.cardmasters_app.event_handlers.tag_automation.sync_tags_from_master_on_creation"
        ]
    },
    "Material Request": {
        "before_validate": "cardmasters_app.cardmasters_app.services.delegation_progress.validate_request",
        "on_change": "cardmasters_app.cardmasters_app.services.delegation_progress.request_changed",
        "on_update_after_submit": "cardmasters_app.cardmasters_app.services.procurement_balance.request_updated",
        "validate": "cardmasters_app.cardmasters_app.services.procurement_source.validate_request_items",
        "before_update_after_submit": [
            "cardmasters_app.cardmasters_app.services.delegation_progress.validate_request",
            "cardmasters_app.cardmasters_app.services.procurement_source.validate_request_items",
        ],
        "on_update": "cardmasters_app.cardmasters_app.services.material_request.complete_production_on_submit",
    },
    "Sales Order": {
        "before_validate": [
            "cardmasters_app.cardmasters_app.services.installation.validate_sales_order",
            "cardmasters_app.cardmasters_app.event_handlers.sales_order.mark_credit_memo_as_sponsored",
            "cardmasters_app.cardmasters_app.services.delivery_schedule.default_item_delivery_times",
        ],
        "before_submit": [
            "cardmasters_app.cardmasters_app.services.sales_order_payment_requirements.validate_payment_requirements",
            "cardmasters_app.cardmasters_app.services.sales_order_workflow.protect_sales_order_workflow",
            "cardmasters_app.cardmasters_app.services.batch_handler.create_batch_on_sales_order_submission"
        ],
        "before_cancel": [
            "cardmasters_app.cardmasters_app.services.sales_order_workflow.protect_sales_order_workflow"
        ],
        "validate": [
            "cardmasters_app.cardmasters_app.services.outstanding_balance.set_sales_order_amounts",
            "cardmasters_app.cardmasters_app.event_handlers.sales_order.set_branch_from_creator_employee",
            "cardmasters_app.cardmasters_app.event_handlers.sales_order.sync_item_branches_with_header",
            "cardmasters_app.cardmasters_app.event_handlers.sales_order.validate_alias_on_facebook_channel",
            "cardmasters_app.cardmasters_app.event_handlers.sales_order.validate_item_rates" # Enforce price list matching
        ],
        "on_update": "cardmasters_app.cardmasters_app.services.outstanding_balance.sync_linked_memo_amounts",
        'on_update_after_submit': [
            "cardmasters_app.cardmasters_app.services.outstanding_balance.sync_linked_memo_amounts",
            "cardmasters_app.cardmasters_app.event_handlers.sales_order.update_work_order_so_status", # Sync workflow state to WO fields
            "cardmasters_app.cardmasters_app.event_handlers.sales_order.validate_item_rates"
        ],
        'before_insert': [
            "cardmasters_app.cardmasters_app.event_handlers.sales_order.update_item_class_on_creation_from_quotation"
        ],
        "on_submit": [
            "cardmasters_app.cardmasters_app.event_handlers.sales_order.manage_grant_usage" # Grant allocation ledger logic
        ],
        "on_cancel": [
            "cardmasters_app.cardmasters_app.services.sales_order_updates.cancel_pending",
            "cardmasters_app.cardmasters_app.event_handlers.sales_order.manage_grant_usage"
        ],
        "before_save": [
            "cardmasters_app.cardmasters_app.services.sales_order_workflow.protect_sales_order_workflow",
            "cardmasters_app.cardmasters_app.event_handlers.sales_order.strip_particulars_spaces"
        ],
        "before_update_after_submit": [
            "cardmasters_app.cardmasters_app.services.sales_order_updates.guard_form_edit",
            "cardmasters_app.cardmasters_app.event_handlers.sales_order.mark_credit_memo_as_sponsored",
            "cardmasters_app.cardmasters_app.services.sales_order_workflow.protect_sales_order_workflow",
            "cardmasters_app.cardmasters_app.services.outstanding_balance.set_sales_order_amounts",
            "cardmasters_app.cardmasters_app.event_handlers.sales_order.manage_grant_update_on_submitted_doc" # Sync grant ledger updates retroactively
        ]
    },
    "Sales Order Item": {
        "before_save": [
            "cardmasters_app.cardmasters_app.event_handlers.sales_order.update_item_class_on_update" # Auto-fill default cost center
        ],
        "on_trash": [
            "cardmasters_app.cardmasters_app.services.batch_handler.remove_sales_order_item_reference"
        ]
    },
    "Job Card": {
        "after_insert" : [
            "cardmasters_app.cardmasters_app.event_handlers.tag_automation.sync_tags_from_master_on_creation"
        ]
    },
    "Purchase Receipt": {
        "before_submit": "cardmasters_app.cardmasters_app.services.procurement_balance.capture",
        "on_submit": "cardmasters_app.cardmasters_app.services.procurement_balance.compare",
        "before_cancel": "cardmasters_app.cardmasters_app.services.procurement_balance.capture",
        "on_cancel": "cardmasters_app.cardmasters_app.services.procurement_balance.compare",
        "before_validate": [
            "cardmasters_app.cardmasters_app.services.batch_handler.assign_procurement_batches",
        ],
        "before_save": [
            "cardmasters_app.cardmasters_app.api.purchase_receipt.warn_matching_purchase_orders",
            "cardmasters_app.cardmasters_app.services.procurement_balance.warn_draft",
        ],
    },
    "Delivery Note": {
        "before_validate": "cardmasters_app.cardmasters_app.services.batch_handler.assign_procurement_batches",
        "validate": [
            "cardmasters_app.cardmasters_app.api.return_processing.enforce_return_master_warehouse", # Receive Sales Returns into Cardmasters return warehouse
            "cardmasters_app.cardmasters_app.services.batch_handler.set_batch_no_for_delivery_note" # Automatically query and assign matches
        ],
        "before_submit": [
            "cardmasters_app.cardmasters_app.api.return_processing.enforce_return_master_warehouse" # Server-side enforcement before stock ledger posting
        ]
    },
    "Sales Invoice": {
        "on_submit": "cardmasters_app.cardmasters_app.services.outstanding_balance.update_so_balance_on_invoice",
        "on_cancel": "cardmasters_app.cardmasters_app.services.outstanding_balance.update_so_balance_on_invoice",
    },
    "Payment Entry": {
        "on_submit": "cardmasters_app.cardmasters_app.services.outstanding_balance.update_so_balance_on_payment", # Recalculate true outstanding
        "on_cancel": "cardmasters_app.cardmasters_app.services.outstanding_balance.update_so_balance_on_payment"
    },
    "Unreconcile Payment": {
        "on_submit": "cardmasters_app.cardmasters_app.event_handlers.payment_entry.clear_reversal_on_unreconcile_tool" # Clean out-of-period links
    },
    "Journal Entry": {
        "on_submit": "cardmasters_app.cardmasters_app.services.outstanding_balance.update_so_balance_on_payment",
        "on_cancel": [
            "cardmasters_app.cardmasters_app.services.outstanding_balance.update_so_balance_on_payment",
            "cardmasters_app.cardmasters_app.event_handlers.payment_entry.clear_reversal_on_je_cancel"
        ]
    },
    "Tag Link": {
        "after_insert": "cardmasters_app.cardmasters_app.event_handlers.tag_automation.sync_linked_documents_on_master_document_tags_addition" # Sync added tags to WO, Job, Artist Card
    },
    "Raven Message": {
        "after_insert": "cardmasters_app.cardmasters_app.event_handlers.raven.broadcast_raven_update" # Real-time chat sound notification alerts
    },
    "Employee": {
        "autoname": "cardmasters_app.cardmasters_app.overrides.employee.autoname" # Override Employee naming patterns
    },
    "Quotation": {
        "on_update": "cardmasters_app.cardmasters_app.event_handlers.quotation.link_so_to_qtn"
    }
}

override_whitelisted_methods = {
    "erpnext.stock.doctype.stock_entry.stock_entry.make_stock_in_entry": "cardmasters_app.cardmasters_app.api.stock_entry_sources.make_stock_in_entry",
    "erpnext.controllers.accounts_controller.update_child_qty_rate": "cardmasters_app.cardmasters_app.services.production_balance.update_child_qty_rate",
    "erpnext.selling.doctype.sales_order.sales_order.get_work_order_items": "cardmasters_app.cardmasters_app.services.production_balance.get_work_order_items",
    "erpnext.stock.doctype.material_request.material_request.make_stock_entry": "cardmasters_app.cardmasters_app.api.stock_entry_sources.make_request_stock_entry",
    "frappe.model.workflow.apply_workflow": "cardmasters_app.cardmasters_app.services.sales_order_workflow.apply_manual_workflow",
    "erpnext.accounts.doctype.process_statement_of_accounts.process_statement_of_accounts.download_statements": "cardmasters_app.cardmasters_app.services.soa_templates.download_statements",
    "erpnext.accounts.doctype.process_statement_of_accounts.process_statement_of_accounts.send_emails": "cardmasters_app.cardmasters_app.services.soa_templates.send_emails",
    "erpnext.accounts.doctype.process_statement_of_accounts.process_statement_of_accounts.send_auto_email": "cardmasters_app.cardmasters_app.services.soa_templates.send_auto_email",
    "frappe.desk.doctype.tag.tag.remove_tag": "cardmasters_app.cardmasters_app.event_handlers.tag_automation.sync_linked_documents_on_master_document_tags_removal",
    "erpnext.selling.doctype.sales_order.sales_order.make_work_orders": "cardmasters_app.cardmasters_app.event_handlers.sales_order.make_work_orders"
}

# Restrict Artist Cards to only show cards where the artist profile is matching the logged-in user
permission_query_conditions = {
    "Artist Card": "cardmasters_app.cardmasters_app.api.artist_card.artist_filter_listview.get_artist_query"
}

required_apps = ["frappe/hrms"]


# Each item in the list will be shown as an app in the apps page
# add_to_apps_screen = [
# 	{
# 		"name": "cardmasters_app",
# 		"logo": "/assets/cardmasters_app/logo.png",
# 		"title": "Cardmasters App",
# 		"route": "/cardmasters_app",
# 		"has_permission": "cardmasters_app.api.permission.has_app_permission"
# 	}
# ]

# Includes in <head>
# ------------------

# include js, css files in header of desk.html
# app_include_css = "/assets/cardmasters_app/css/cardmasters_app.css"
# app_include_js = "/assets/cardmasters_app/js/cardmasters_app.js"

# include js, css files in header of web template
# web_include_css = "/assets/cardmasters_app/css/cardmasters_app.css"
# web_include_js = "/assets/cardmasters_app/js/cardmasters_app.js"

# include custom scss in every website theme (without file extension ".scss")
# website_theme_scss = "cardmasters_app/public/scss/website"

# include js, css files in header of web form
# webform_include_js = {"doctype": "public/js/doctype.js"}
# webform_include_css = {"doctype": "public/css/doctype.css"}

# include js in page
# page_js = {"page" : "public/js/file.js"}

# include js in doctype views
# doctype_js = {"doctype" : "public/js/doctype.js"}
doctype_list_js = {"Work Order": "public/js/work_order_list.js"}
# doctype_tree_js = {"doctype" : "public/js/doctype_tree.js"}
# doctype_calendar_js = {"doctype" : "public/js/doctype_calendar.js"}

# Svg Icons
# ------------------
# include app icons in desk
# app_include_icons = "cardmasters_app/public/icons.svg"

# Home Pages
# ----------

# application home page (will override Website Settings)
# home_page = "login"

# website user home page (by Role)
# role_home_page = {
# 	"Role": "home_page"
# }

# Generators
# ----------

# automatically create page for each record of this doctype
# website_generators = ["Web Page"]

# Jinja
# ----------

# add methods and filters to jinja environment
# jinja = {
# 	"methods": "cardmasters_app.utils.jinja_methods",
# 	"filters": "cardmasters_app.utils.jinja_filters"
# }

# Installation
# ------------

# before_install = "cardmasters_app.install.before_install"
# after_install = "cardmasters_app.install.after_install"

# Uninstallation
# ------------

# before_uninstall = "cardmasters_app.uninstall.before_uninstall"
# after_uninstall = "cardmasters_app.uninstall.after_uninstall"

# Integration Setup
# ------------------
# To set up dependencies/integrations with other apps
# Name of the app being installed is passed as an argument

# before_app_install = "cardmasters_app.utils.before_app_install"
# after_app_install = "cardmasters_app.utils.after_app_install"

# Integration Cleanup
# -------------------
# To clean up dependencies/integrations with other apps
# Name of the app being uninstalled is passed as an argument

# before_app_uninstall = "cardmasters_app.utils.before_app_uninstall"
# after_app_uninstall = "cardmasters_app.utils.after_app_uninstall"

# Desk Notifications
# ------------------
# See frappe.core.notifications.get_notification_config

# notification_config = "cardmasters_app.notifications.get_notification_config"

# Permissions
# -----------
# Permissions evaluated in scripted ways

# permission_query_conditions = {
# 	"Event": "frappe.desk.doctype.event.event.get_permission_query_conditions",
# }
#
# has_permission = {
# 	"Event": "frappe.desk.doctype.event.event.has_permission",
# }

# DocType Class
# ---------------
# Override standard doctype classes

# override_doctype_class = {
# 	"ToDo": "custom_app.overrides.CustomToDo"
# }

# Document Events
# ---------------
# Hook on document methods and events

# doc_events = {
# 	"*": {
# 		"on_update": "method",
# 		"on_cancel": "method",
# 		"on_trash": "method"
# 	}
# }

# Scheduled Tasks
# ---------------

scheduler_events = {
	# "all": [
	# 	"cardmasters_app.tasks.all"
	# ],
	"daily": [
		"cardmasters_app.cardmasters_app.tasks.process_rolling_resets"
	],
	# "hourly": [
	# 	"cardmasters_app.tasks.hourly"
	# ],
	# "weekly": [
	# 	"cardmasters_app.tasks.weekly"
	# ],
	# "monthly": [
	# 	"cardmasters_app.tasks.monthly"
	# ],
}

# Testing
# -------

# before_tests = "cardmasters_app.install.before_tests"

# Overriding Methods
# ------------------------------
#
# override_whitelisted_methods = {
# 	"frappe.desk.doctype.event.event.get_events": "cardmasters_app.event.get_events"
# }
#
# each overriding function accepts a `data` argument;
# generated from the base implementation of the doctype dashboard,
# along with any modifications made in other Frappe apps
# override_doctype_dashboards = {
# 	"Task": "cardmasters_app.task.get_dashboard_data"
# }

# exempt linked doctypes from being automatically cancelled
#
# auto_cancel_exempted_doctypes = ["Auto Repeat"]

# Ignore links to specified DocTypes when deleting documents
# -----------------------------------------------------------

# ignore_links_on_delete = ["Communication", "ToDo"]

# Request Events
# ----------------
# before_request = ["cardmasters_app.utils.before_request"]
# after_request = ["cardmasters_app.utils.after_request"]

# Job Events
# ----------
# before_job = ["cardmasters_app.utils.before_job"]
# after_job = ["cardmasters_app.utils.after_job"]

# User Data Protection
# --------------------

# user_data_fields = [
# 	{
# 		"doctype": "{doctype_1}",
# 		"filter_by": "{filter_by}",
# 		"redact_fields": ["{field_1}", "{field_2}"],
# 		"partial": 1,
# 	},
# 	{
# 		"doctype": "{doctype_2}",
# 		"filter_by": "{filter_by}",
# 		"partial": 1,
# 	},
# 	{
# 		"doctype": "{doctype_3}",
# 		"strict": False,
# 	},
# 	{
# 		"doctype": "{doctype_4}"
# 	}
# ]

# Authentication and authorization
# --------------------------------

# auth_hooks = [
# 	"cardmasters_app.auth.validate"
# ]

# Automatically update python controller files with type annotations for this app.
# export_python_type_annotations = True

# default_log_clearing_doctypes = {
# 	"Logging DocType Name": 30  # days to retain logs
# }

# Desk-managed SOA templates: native report/PDF/email pipeline, custom presentation.
process_soa_html = {
    "General Ledger": "cardmasters_app/templates/soa/dispatcher.html",
    "Accounts Receivable": "cardmasters_app/templates/soa/dispatcher.html",
}
jinja = {"methods": ["cardmasters_app.cardmasters_app.services.soa_templates.render_soa_template"]}
# Idempotent setup also installs starter templates on fresh sites and preserves Desk edits.
after_migrate = [
    "cardmasters_app.cardmasters_app.services.installation.backfill_manufacture_entries",
    "cardmasters_app.cardmasters_app.services.sales_order_customer.ensure_history_field",
    "cardmasters_app.cardmasters_app.patches.add_soa_templates.execute",
    "cardmasters_app.cardmasters_app.patches.add_sales_order_soa_template.execute",
]
