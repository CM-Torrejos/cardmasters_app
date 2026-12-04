(function() {
	// For Project Automation
	let PROJECT_AUTOMATION_DISABLED = 0;
	let PROJECT_THRESHOLD = 100000; 
	let PROJECT_ITEMS = [];
	
	// For Custom Work Order Pill
	let WO_CONCLUDED_STATES = [];
	let WO_DRAFT_STATUS = 'Draft';
	let WO_NOT_STARTED_STATUS = 'Not Started';
	let WO_IN_PRODUCTION_STATUS = 'In Production';
	let WO_IN_CLAIMING_STATUS = 'In Claiming';
	
	frappe.ui.form.on('Sales Order', {
		setup: function(frm) {
			const standard_make_purchase_order = frm.cscript.make_purchase_order;
			frm.cscript.make_purchase_order = function () {
				const has_pending_items = frm.doc.items.some(item =>
					flt(item.stock_qty) > this.get_ordered_qty(item, frm.doc)
				);
				if (has_pending_items) return standard_make_purchase_order.call(this);
				return frappe.new_doc('Purchase Order', { company: frm.doc.company });
			};

			// Desk caches forms; reset the reminder when navigating away or reopening.
			frappe.router.on('change', () => {
				frm.__payment_warning_order = null;
			});
			
			// 1. Access the bootinfo dictionary synchronously
			let settings = frappe.boot.cardmasters_settings;
			
			if (settings) {
				// 2. Hydrate Kill Switch
				PROJECT_AUTOMATION_DISABLED = settings.project_automation_disabled || 0;
				
				// 3. Hydrate Magic Number
				if (settings.item_price_threshold) {
					PROJECT_THRESHOLD = settings.item_price_threshold;
				}
				
				// 4. Populate Child Table Items
				if (settings.project_items_table) {
					PROJECT_ITEMS = settings.project_items_table.map(row => row.item_code);
				}
				
				// 5. Hydrate Work Order Statuses
				if (settings.wo_finished_items_workflow_state) {
					WO_CONCLUDED_STATES = settings.wo_finished_items_workflow_state.map(row => row.workflow_state);
				}
				if (settings.wo_draft_status) { WO_DRAFT_STATUS = settings.wo_draft_status; }
				if (settings.wo_not_started_status) { WO_NOT_STARTED_STATUS = settings.wo_not_started_status; }
				if (settings.wo_in_production_status) { WO_IN_PRODUCTION_STATUS = settings.wo_in_production_status; }
				if (settings.wo_in_claiming_status) { WO_IN_CLAIMING_STATUS = settings.wo_in_claiming_status; }
			}
		},

		onload: function(frm) {
			set_branch_from_current_user_employee(frm);

			if (frm.is_new() && frm.doc.branch) {
				set_company_address_from_branch(frm);
			}
		},
		
		refresh: function(frm) {
			show_payment_requirement_warning(frm);
			const invalid_statuses = ['On Hold', 'Cancelled', 'Closed', 'Draft'];
			set_branch_from_current_user_employee(frm);
			
			// Set Secondary Status Pill
			cardmasters.utils.set_workflow_state_pill(frm, frm.doc.workflow_state);
			
			// Render Work Order Progress HTML block
			render_sales_order_progress(frm);
			
			// Set Update Items Button
			if (frappe.model.can_write("Sales Order")) {
				set_update_items_button(frm);
				if (!frm.is_new() && frm.doc.docstatus !== 2) {
					frm.add_custom_button(__("Sync Deadlines"), () => sync_deadlines(frm), __("Actions"));
				}
			}
			
			if (frm.doc.docstatus === 1 && frappe.model.can_create('Purchase Receipt')) {
				frm.add_custom_button(__('Purchase Receipt'), () => {
					frappe.model.open_mapped_doc({
						method: 'cardmasters_app.cardmasters_app.api.purchase_receipt.make_procurement_receipt',
						frm
					});
				}, __('Create'));
			}

			// Set Complaint, Quotation, and Credit Memo
			if (!frm.is_new() && !invalid_statuses.includes(frm.doc.status)) {
				if (frappe.model.can_create('Stock Entry')) {
					set_batched_material_transfer_button(frm);
				}
				// Artist card button can only be seen by the user with access
				if (frappe.model.can_create("Artist Card")) {
					set_artist_card_button(frm, invalid_statuses);
				}
				set_complaint_button(frm);
				set_credit_memo_button(frm);
				set_quotation_button(frm);
			}
			if (!frm.is_new() && frm.doc.docstatus === 0
				&& frm.doc.custom_payment_method === 'Credit Memo') {
				set_credit_memo_button(frm);
			}
			
			// Render Outstanding balance
			render_outstanding_balance(frm)

			// Render the customer's company-specific dashboard balance
			render_customer_total_unpaid(frm);
			render_customer_sales_order_outstanding(frm);
			
		},
		
		custom_payment_method: function(frm) {
			if (frm.doc.custom_payment_method === 'Credit Memo') {
				return frm.set_value('custom_sponsored', 1);
			}
		},

		workflow_state: function(frm) {
			cardmasters.utils.set_workflow_state_pill(frm, frm.doc.workflow_state);
		},
		
		// Sales Channels
		custom_sales_channel: function(frm){
			validate_sales_partner(frm);
		},

		customer: function(frm) {
			render_customer_total_unpaid(frm);
			render_customer_sales_order_outstanding(frm);
		},

		company: function(frm) {
			render_customer_total_unpaid(frm);
			render_customer_sales_order_outstanding(frm);

			if (frm.doc.branch) {
				setTimeout(() => set_company_address_from_branch(frm), 300);
			}
		},
		
		// Grant stuff
		custom_grant: function(frm) {
			set_grant(frm);
		},
		
		// Declare lost
		before_workflow_action: (frm) => {
			return set_declare_lost_button(frm); 
		},
		
		// Project Validation
		validate: function(frm) {
			// If a project is already linked, proceed with save normally
			validate_project(frm);
		},

		branch(frm) {
			set_company_address_from_branch(frm);
		}
	});

	frappe.ui.form.on('Sales Order Item', {
        item_code(frm, cdt, cdn) {
            let row = locals[cdt][cdn];

            // If item_code was removed/cleared, do nothing
            if (!row.item_code) {
                return;
            }

            // Check if particulars already has content (handles plain text & rich-text HTML)
            const has_content = value => value && (/<img\b/i.test(value) || value.replace(/<[^>]*>/g, '').trim());

            // If particulars is NOT blank, protect existing text and do not overwrite
            if (has_content(row.custom_particulars)) {
                return;
            }

            // If particulars IS blank, fetch the template for the item
            frappe.db.get_value('Item', row.item_code, 'custom_particulars_template')
                .then(r => {
                    let template = (r.message && r.message.custom_particulars_template) 
                        ? r.message.custom_particulars_template 
                        : '';

                    if (template && !has_content(row.custom_particulars)) {
                        frappe.model.set_value(cdt, cdn, 'custom_particulars', template);
                    }
                });
        }
    });

	function set_branch_from_current_user_employee(frm) {
		if (!frm.is_new() || frm.doc.branch || frm.__setting_employee_branch) {
			return;
		}

		frm.__setting_employee_branch = true;
		frappe.call({
			method: 'cardmasters_app.cardmasters_app.api.sales_order.get_current_user_employee_branch',
			callback: function(r) {
				if (r.message && !frm.doc.branch) {
					frm.set_value('branch', r.message);
				}
			},
			always: function() {
				frm.__setting_employee_branch = false;
			}
		});
	}

	function set_batched_material_transfer_button(frm) {
		frm.add_custom_button(__('Batch Stock Entry'), function() {
			frappe.model.open_mapped_doc({
				method: 'cardmasters_app.cardmasters_app.api.sales_order.make_batched_material_transfer',
				frm: frm
			});
		}, __('Create'));
	}
	
	async function sync_deadlines(frm) {
		if (frm.is_dirty()) {
			frappe.msgprint(__("Save the Sales Order before syncing deadlines."));
			return;
		}

		const sales_order = frm.doc.name;
		const api = "cardmasters_app.cardmasters_app.api.sales_order";
		const preview = await frappe.xcall(`${api}.get_deadline_sync_preview`, {sales_order});
		if (!preview.documents.length) {
			frappe.msgprint(__("No linked Artist Card or Work Order deadlines need updating."));
			return;
		}

		const escape = frappe.utils.escape_html;
		const date = frappe.datetime.str_to_user(preview.delivery_date);
		const documents = preview.documents.map(({doctype, name, old_deadline}) => {
			const old_date = old_deadline ? frappe.datetime.str_to_user(old_deadline.slice(0, 10)) : __("No deadline");
			return `<li>${escape(__(doctype))} ${escape(name)} (${escape(old_date)})</li>`;
		}).join("");
		const message = `<p>${__("Are you sure you want to set the deadline to {0} for these documents?", [escape(date)])}</p>
			<ul style="max-height: 16rem; overflow-y: auto;">${documents}</ul>`;

		frappe.confirm(message, async () => {
			const {message: count} = await frappe.call({
				method: `${api}.sync_deadlines`,
				args: {sales_order, preview: JSON.stringify(preview)},
				freeze: true,
				freeze_message: __("Syncing deadlines...")
			});
			frappe.show_alert({message: __("Updated deadlines on {0} document(s).", [count]), indicator: "green"});
		});
	}

	function set_update_items_button(frm) {
		
		let settings = frappe.boot.cardmasters_settings;
		
		// 2. Check the kill switch: If disabled, exit the function immediately
		if (settings && settings.item_details_validation_disabled) {
			return; 
		}
		
		if (frm.doc.docstatus === 1) {
			
			// 1. Remove the standard core button so users can't click it
			frm.remove_custom_button('Update Items'); 
			
			// 2. Add your own button with the exact same name
			frm.add_custom_button('Update Items', async () => {
				const status = await frappe.xcall(
					"cardmasters_app.cardmasters_app.services.sales_order_customer.customer_edit_status",
					{sales_order: frm.doc.name}
				);
				if (status.customer !== frm.doc.customer) {
					await frm.reload_doc();
					frappe.msgprint(__("The customer changed. Open Update Items again."));
					return;
				}
				
				// --- NO MORE 'opts' --- 
				// We hardcode the Sales Order specific parameters instead
				const cannot_add_row = false;
				const child_docname = "items";
				const child_meta = frappe.get_meta(`${frm.doc.doctype} Item`);
				
				// Manually check if any item has reserved stock 
				const has_reserved_stock = frm.doc.items.some(d => d.stock_reserved_qty > 0);
				
				// Optional chaining (?.) prevents errors if precision isn't found
				const get_precision = (fieldname) => child_meta.fields.find((f) => f.fieldname == fieldname)?.precision;
				
				// Store mapped data in a local variable instead of "this.data"
				let dialog_data = frm.doc.items.map((d) => {
					return {
						docname: d.name,
						name: d.name,
						item_code: d.item_code,
						delivery_date: d.delivery_date,
						schedule_date: d.schedule_date,
						conversion_factor: d.conversion_factor,
						qty: d.qty,
						rate: d.rate,
						uom: d.uom,
						fg_item: d.fg_item,
						fg_item_qty: d.fg_item_qty,
						custom_item_specifics: d.custom_item_specifics,
						custom_particulars: d.custom_particulars
					};
				});
				
				const fields = [
					{ fieldtype: "Data", fieldname: "docname", read_only: 1, hidden: 1 },
					{
						fieldtype: "Link",
						fieldname: "item_code",
						options: "Item",
						in_list_view: 1,
						read_only: 0,
						disabled: 0,
						label: __("Item Code"),
						get_query: function () {
							return { query: "erpnext.controllers.queries.item_query", filters: { is_sales_item: 1 } };
						},
						onchange: function () {
							const me = this;
							frm.call({
								method: "erpnext.stock.get_item_details.get_item_details",
								args: {
									doc: frm.doc,
									args: {
										item_code: this.value,
										set_warehouse: frm.doc.set_warehouse,
										customer: dialog.get_value("new_customer") || frm.doc.customer,
										currency: frm.doc.currency,
										conversion_rate: frm.doc.conversion_rate,
										price_list: frm.doc.selling_price_list,
										price_list_currency: frm.doc.price_list_currency,
										plc_conversion_rate: frm.doc.plc_conversion_rate,
										company: frm.doc.company,
										order_type: frm.doc.order_type,
										is_pos: cint(frm.doc.is_pos),
										ignore_pricing_rule: frm.doc.ignore_pricing_rule,
										doctype: frm.doc.doctype,
										name: frm.doc.name,
										qty: me.doc.qty || 1,
										uom: me.doc.uom,
										pos_profile: cint(frm.doc.is_pos) ? frm.doc.pos_profile : "",
										tax_category: frm.doc.tax_category,
										child_doctype: frm.doc.doctype + " Item",
									},
								},
								callback: function (r) {
									if (r.message) {
										const { qty, price_list_rate: rate, uom, conversion_factor, bom_no } = r.message;
										const row = dialog.fields_dict.trans_items.df.data.find((doc) => doc.idx == me.doc.idx);
										if (row) {
											Object.assign(row, {
												conversion_factor: me.doc.conversion_factor || conversion_factor,
												uom: me.doc.uom || uom,
												qty: me.doc.qty || qty,
												rate: me.doc.rate || rate,
												bom_no: bom_no,
											});
											dialog.fields_dict.trans_items.grid.refresh();
										}
									}
								},
							});
						},
					},
					{
						fieldtype: "Link",
						fieldname: "uom",
						options: "UOM",
						read_only: 0,
						label: __("UOM"),
						reqd: 1,
						onchange: function () {
							frappe.call({
								method: "erpnext.stock.get_item_details.get_conversion_factor",
								args: { item_code: this.doc.item_code, uom: this.value },
								callback: (r) => {
									if (!r.exc) {
										if (this.doc.conversion_factor == r.message.conversion_factor) return;
										const docname = this.doc.docname;
										dialog.fields_dict.trans_items.df.data.some((doc) => {
											if (doc.docname == docname) {
												doc.conversion_factor = r.message.conversion_factor;
												dialog.fields_dict.trans_items.grid.refresh();
												return true;
											}
										});
									}
								},
							});
						},
					},
					{ fieldtype: "Date", fieldname: "delivery_date", in_list_view: 1, label: __("Delivery Date"), reqd: 1 },
					{ fieldtype: "Float", fieldname: "conversion_factor", label: __("Conversion Factor"), precision: get_precision("conversion_factor") },
					{ fieldtype: "Float", fieldname: "qty", default: 0, read_only: 0, in_list_view: 1, label: __("Qty"), precision: get_precision("qty") },
					{ fieldtype: "Currency", fieldname: "rate", options: "currency", default: 0, read_only: 0, in_list_view: 1, label: __("Rate"), precision: get_precision("rate") },
					{ fieldtype: "Small Text", fieldname: "custom_item_specifics", in_list_view: 1, label: __("Item Specifics") },
					{ fieldtype: "Text Editor", fieldname: "custom_particulars", in_list_view: 1, label: __("Particulars") },
				];
				
				let selected_customer = status.customer;
				const detail_fields = [
					["contact_person", __("Contact Person"), "Contact", "frappe.contacts.doctype.contact.contact.contact_query"],
					["customer_address", __("Billing Address"), "Address", "frappe.contacts.doctype.address.address.address_query"],
					["shipping_address_name", __("Shipping Address"), "Address", "frappe.contacts.doctype.address.address.address_query"]
				];

				let dialog = new frappe.ui.Dialog({
					title: __("Update Items"),
					size: "extra-large",
					fields: [
						...(status.locked ? [{
							fieldtype: "HTML",
							fieldname: "customer_lock_message",
							options: __("Customer edit is permanently locked.")
						}] : [{
							fieldtype: "Link", fieldname: "new_customer", label: __("Customer"),
							options: "Customer", default: status.customer, reqd: 1,
							get_query: () => ({filters: {disabled: 0}}),
							onchange: function () {
								const customer = this.get_value();
								if (customer === selected_customer) return;
								selected_customer = customer;
								for (const [fieldname] of detail_fields) {
									dialog.set_value(fieldname, customer === status.customer
										? status.customer_details[fieldname] : null);
								}
							}
						}, ...detail_fields.map(([fieldname, label, options, query]) => ({
							fieldtype: "Link", fieldname, label, options,
							default: status.customer_details[fieldname],
							get_query: () => ({
								query,
								filters: {link_doctype: "Customer", link_name: selected_customer || ""}
							})
						}))]),
						{ fieldname: "trans_items", fieldtype: "Table", label: "Items", cannot_add_rows: cannot_add_row, in_place_edit: false, reqd: 1, data: dialog_data, get_data: () => { return dialog_data; }, fields: fields }
					],
					primary_action: function () {
						if (has_reserved_stock) {
							this.hide();
							frappe.confirm(
								__("The reserved stock will be released when you update items. Are you certain you wish to proceed?"),
								() => this.update_items(),
								() => this.show() 
							);
						} else {
							this.update_items();
						}
					},
					
					update_items: function () {
						const values = this.get_values();
						if (!values) return;
						
						const trans_items = values.trans_items
						.filter((item) => !!item.item_code)
						.map((item) => {
							// Strip leading and trailing whitespace exactly like your Python script does
							if (item.custom_item_specifics) {
								item.custom_item_specifics = String(item.custom_item_specifics).trim();
							}
							if (item.custom_particulars) {
								item.custom_particulars = String(item.custom_particulars).trim();
							}
							item.price_list_rate = item.rate;
							return item;
						});
						const customer = values.new_customer;
						const customer_changed = !status.locked && customer && customer !== status.customer;
						const customer_details = {};
						if (!status.locked) {
							for (const [fieldname] of detail_fields) {
								const value = values[fieldname] || null;
								const original = customer_changed ? null : status.customer_details[fieldname] || null;
								if (value !== original) customer_details[fieldname] = value;
							}
						}
						const details_changed = Object.keys(customer_details).length > 0;

						// PHASE 3: Define final execution API (Helper Function)
						const proceed_with_update = (project_name = null) => {
							frappe.call({
								method: "cardmasters_app.cardmasters_app.api.sales_order.update_custom_child_fields",
								freeze: true,
								args: {
									parent_doctype: frm.doc.doctype,
									trans_items: trans_items,
									parent_doctype_name: frm.doc.name,
									child_docname: child_docname,
									new_project_name: project_name,
									new_customer: customer_changed ? customer : undefined,
									expected_customer: customer_changed || details_changed ? status.customer : undefined,
									customer_details: details_changed ? customer_details : undefined,
									expected_modified: customer_changed || details_changed ? status.modified : undefined
								},
								callback: function () {
									frm.reload_doc();
								},
							});
							this.hide();
							refresh_field("items");
						};
						
						// PHASE 2: Define Project Check Logic (Helper Function)
						const check_project_and_proceed = () => {
							if (!frm.doc.project) {
								let needs_project = trans_items.some(item => item_requires_project(item, frm));
								
								if (needs_project) {
									let project_prompt = frappe.prompt([
										{ fieldtype: 'HTML', fieldname: 'instruction_message', options: '<div style="margin-bottom: 15px; font-size: 13px; color: var(--text-muted);">Updating this Sales Order introduces high-value items (100K+) or project-specific items.<br><br><b>A Project is required to proceed.</b> Please enter a unique name below to automatically create and link the project.</div>' },
										{ label: 'Project Name', fieldname: 'project_name', fieldtype: 'Data', reqd: 1 }
									], function(values) {
										frappe.call({
											method: "cardmasters_app.cardmasters_app.api.sales_order.create_project_for_sales_order",
											args: {
												project_name: values.project_name,
												branch: frm.doc.branch
											},
											callback: function(r) {
												if (r.message) {
													frappe.hide_progress();
													frappe.show_alert({message: `Project ${r.message} created and will be linked.`, indicator: 'green'});
													proceed_with_update(r.message);
												} else {
													frappe.hide_progress();
												}
											},
											error: () => frappe.hide_progress()
										});
									}, 'Project Required', 'Create & Update');
									
									// 🎨 Phase 2 Polish: Gray out background behind Project prompt
									project_prompt.$wrapper.css('background-color', 'rgba(30, 30, 30, 0.75)');
									return; 
								}
							}
							proceed_with_update();
						};
						
						if (customer_changed) {
							frappe.confirm(
								__("Apply this order’s PO, prices, taxes and payment terms to the selected customer? Blank billing, shipping and contact fields will use the selected customer’s defaults."),
								check_project_and_proceed
							);
						} else {
							check_project_and_proceed();
						}
					},
					primary_action_label: __("Update"),
				});
				
				dialog.show();
			});
		}
		
	}
	
	function set_artist_card_button(frm, invalid_statuses) {
		if (!invalid_statuses.includes(frm.doc.status)) {
			frm.add_custom_button(__('Artist Card'), function() {
				frappe.new_doc('Artist Card', {
					sales_order: frm.doc.name,
					customer: frm.doc.customer,
					deadline: frm.doc.delivery_date,
					date_created: frappe.datetime.get_today(),
					rush_order: frm.doc.custom_rush_order,
				});
			}, __('Create'));
		}
	}
	
	function set_complaint_button(frm) {
		frm.add_custom_button(__('Complaint'), function() {
			frappe.new_doc('Complaint', {
				sales_order: frm.doc.name,
				customer: frm.doc.customer,
			});
		}, __('Create'));
	}
	
	function show_payment_requirement_warning(frm) {
		if (frm.doc.docstatus !== 1 || frm.__payment_warning_order === frm.doc.name) {
			return;
		}
		const name = frm.doc.name;
		frm.__payment_warning_order = name;
		frappe.call({
			method: 'cardmasters_app.cardmasters_app.services.sales_order_payment_requirements.get_payment_requirement_warnings',
			args: {sales_order: name},
			callback: function(r) {
				const warnings = r.message || [];
				const route = frappe.get_route();
				if (frm.doc.name !== name || frm.doc.docstatus !== 1 || !warnings.length
					|| route[0] !== 'Form' || route[1] !== 'Sales Order' || route[2] !== name) {
					return;
				}
				frappe.msgprint({
					title: __('Missing Payment Requirement'),
					indicator: 'orange',
					message: warnings.map(message => frappe.utils.escape_html(message)).join('<br>')
						+ '<br><br>' + __('This is a reminder only. You can continue working with this submitted Sales Order.'),
				});
			},
		});
	}

	function set_credit_memo_button(frm) {
		frm.add_custom_button(__('Credit Memo'), function() {
			// Get the address display string (or empty string if null)
			let raw_address = frm.doc.address_display || "";
			
			// Clean HTML tags (replace <br> with comma, then strip other tags)
			let clean_address = raw_address
			.replace(/<br\s*[\/]?>/gi, ", ")       // 1. Replace all <br>, <br/>, or <BR> tags with a comma and space
			.replace(/<\/?[^>]+(>|$)/g, "")        // 2. Strip all other HTML tags (like <div> or <span>)
			.replace(/\s\s+/g, ' ')                // 3. Collapse multiple consecutive spaces into a single space
			.trim()                                // 4. Remove whitespace and newlines from the start and end of the string
			.replace(/,\s*$/, "");                 // 5. Remove a comma (and any trailing space) if it's at the very end
			
			frappe.new_doc('Credit Memo', {
				sales_order: frm.doc.name,
				customer: frm.doc.customer,
				address: frm.doc.customer_address,
				address_display: clean_address,
			}, function(credit_memo) {
				set_credit_memo_sponsored_items(frm, credit_memo);
			});
		}, __('Create'));
	}

	function set_credit_memo_sponsored_items(frm, credit_memo) {
		(credit_memo.sponsored_items_table || []).splice(0);

		(frm.doc.items || []).forEach(function(item) {
			let row = frappe.model.add_child(
				credit_memo,
				'Credit Memo Sponsored Item',
				'sponsored_items_table'
			);

			row.item_code = item.item_code;
			row.particulars = item.custom_particulars || item.description || item.item_name;
			row.quantity = item.qty;
			row.rate = item.rate;
			row.amount = item.amount;
			row.sponsored_rate = item.rate;
			row.sales_order_item = item.name;
		});
	}
	
	function set_quotation_button(frm) {
		frm.add_custom_button(__('Quotation'), function() {
			frappe.model.open_mapped_doc({
				method: "cardmasters_app.cardmasters_app.api.sales_order.make_quotation_from_so",
				frm: frm
			});
		}, __("Create"));
	}
	
	async function render_sales_order_progress(frm) {
		const render_id = frm.__so_progress_render_id = (frm.__so_progress_render_id || 0) + 1;
		const summary = frm.fields_dict.custom_progress_summary?.$wrapper;
		const backjobs = frm.fields_dict.custom_backjob_summary?.$wrapper;
		const dashboard = frm.fields_dict.custom_procurement_progress?.$wrapper;
		if (frm.is_new()) {
			dashboard?.html(progress_message(__("Save this Sales Order to view procurement.")));
			summary?.empty();
			backjobs?.empty();
			return;
		}

		const sales_order_name = frm.doc.name;
		dashboard?.html(progress_message(__("Loading procurement…")));
		const [work_orders, procurement] = await Promise.all([
			frappe.xcall('frappe.client.get_list', {
				doctype: 'Work Order',
				filters: { docstatus: ['!=', 2] },
				or_filters: [
					['Work Order', 'sales_order', '=', sales_order_name],
					['Work Order', 'custom_document_id', '=', sales_order_name]
				],
				fields: ['name', 'workflow_state', 'status', 'qty', 'custom_bypass', 'sales_order_item',
					'custom_document_id', 'custom_document_item_id', 'custom_production_type'],
				limit_page_length: 0
			}).catch(() => null),
			frappe.xcall(
				'cardmasters_app.cardmasters_app.api.sales_order.get_sales_order_procurement_progress',
				{ sales_order_name, include_materials: true }
			).catch(() => null)
		]);
		if (frm.__so_progress_render_id !== render_id || frm.doc.name !== sales_order_name) return;

		const all_groups = Object.entries(procurement || {});
		dashboard?.html(progress_card_styles() + (procurement
			? render_procurement_dashboard(frm.doc.items || [], all_groups)
			: progress_message(__('Procurement information unavailable.'))));

		const [withdrawals_by_work_order, batch_delivery_by_work_order] = await Promise.all([
			new Promise(resolve => load_work_order_withdrawals(work_orders || [], resolve)),
			work_orders?.length ? load_sales_order_batch_delivery(sales_order_name) : {}
		]);
		if (frm.__so_progress_render_id !== render_id || frm.doc.name !== sales_order_name) return;

		const items = frm.doc.items || [];
		const standard_work_orders = work_orders?.filter(wo => wo.custom_production_type !== 'Backjob') || [];
		const backjob_work_orders = work_orders?.filter(wo =>
			wo.custom_production_type === 'Backjob' && wo.custom_document_id === sales_order_name
		) || [];
		const work_order_items = new Set(standard_work_orders.map(wo => wo.sales_order_item));
		const backjob_items = new Set(backjob_work_orders.map(wo => wo.custom_document_item_id));
		const procurement_rows = new Map(all_groups.filter(([, group]) => group.service_row));
		const work_order_cards = render_work_order_cards(
			items.filter(item => !procurement_rows.has(item.name) || work_order_items.has(item.name)),
			standard_work_orders, 'sales_order_item', withdrawals_by_work_order,
			batch_delivery_by_work_order, procurement_rows
		);
		const backjob_cards = render_work_order_cards(
			items.filter(item => backjob_items.has(item.name)),
			backjob_work_orders, 'custom_document_item_id', withdrawals_by_work_order,
			batch_delivery_by_work_order
		);
		const procurement_cards = render_procurement_cards(items, procurement_rows);
		const styles = progress_card_styles();
		let summary_html = styles + render_progress_section(
			__('Work Order Progress'), work_orders
				? work_order_cards || progress_message(__('No Work Order progress to show.'))
				: progress_message(__('Work Order progress unavailable.'))
		);
		if (procurement_cards || !procurement) {
			summary_html += render_progress_section(
				__('Procurement Progress'), procurement_cards || progress_message(__('Procurement progress unavailable.')), true
			);
		}
		summary?.html(summary_html);
		backjobs?.html(styles + render_progress_section(
			__('Backjobs'), work_orders
				? backjob_cards || progress_message(__('No Backjob Work Orders found.'))
				: progress_message(__('Backjob progress unavailable.')),
			true
		));
	}

	function load_sales_order_batch_delivery(sales_order_name) {
		return new Promise(resolve => {
			frappe.call({
				method: 'cardmasters_app.cardmasters_app.api.sales_order.get_sales_order_batch_transit',
				args: { sales_order_name },
				callback: response => resolve(response.message || {}),
				error: () => resolve(null)
			});
		});
	}

	function load_work_order_withdrawals(work_orders, callback) {
		const work_order_names = work_orders.map(wo => wo.name);
		if (!work_order_names.length) {
			callback({});
			return;
		}

		frappe.call({
			method: 'frappe.client.get_list',
			args: {
				doctype: 'Stock Entry',
				filters: {
					work_order: ['in', work_order_names],
					stock_entry_type: 'Material Transfer for Manufacture',
					docstatus: 1
				},
				fields: ['name', 'work_order'],
				order_by: 'posting_date asc, posting_time asc, creation asc',
				limit: 0
			},
			callback: function(response) {
				const grouped = {};
				(response.message || []).forEach(stock_entry => {
					if (!grouped[stock_entry.work_order]) {
						grouped[stock_entry.work_order] = [];
					}
					grouped[stock_entry.work_order].push(stock_entry.name);
				});
				callback(grouped);
			},
			error: function() {
				// Keep the progress UI usable if this user cannot read Stock Entries.
				callback({});
			}
		});
	}

	function render_progress_section(title, content, divider = false) {
		return `<section class="so-progress-section ${divider ? 'so-progress-section--divider' : ''}">
			<h4>${title}</h4>
			${content}
		</section>`;
	}

	function progress_message(message) {
		return `<p class="so-progress-empty">${message}</p>`;
	}

	function render_work_order_cards(
		items, work_orders, row_link_field, withdrawals_by_work_order, batch_delivery_by_work_order, procurement_rows
	) {
		return items.map(so_item => {
			const linked_work_orders = work_orders.filter(wo => wo[row_link_field] === so_item.name);
			const total_work_order_qty = linked_work_orders.reduce((total, wo) => total + Number(wo.qty || 0), 0);
			let rows = linked_work_orders.map(wo => `
					<tr>
						<td><a href="/app/work-order/${encodeURIComponent(wo.name)}" target="_blank"><strong>${escape_progress_value(wo.name)}</strong></a></td>
						<td class="text-right">${escape_progress_value(wo.qty)}</td>
						<td>${get_work_order_production_status(wo, escape_progress_value)}</td>
						<td>${render_withdrawal_links(withdrawals_by_work_order[wo.name] || [], escape_progress_value)}</td>
						<td>${wo.status === 'Completed' ? __('Consumption entry submitted') : __('No consumption entry submitted')}</td>
						<td class="so-progress-delivery">${escape_progress_value(get_work_order_delivery_status(wo, batch_delivery_by_work_order))}</td>
					</tr>`).join('');

			if (!linked_work_orders.length) {
				rows += `<tr class="so-progress-empty"><td colspan="6">${__('No Work Order created')}</td></tr>`;
			} else if (procurement_rows && !procurement_rows.has(so_item.name) && Number(so_item.qty || 0) > total_work_order_qty) {
				const remaining_qty = Number(so_item.qty || 0) - total_work_order_qty;
				rows += `<tr class="so-progress-empty"><td colspan="6">${__('No Work Order created for remaining quantity')}: ${escape_progress_value(remaining_qty)}</td></tr>`;
			}

			return render_progress_card(so_item, progress_table([
				__('Work Order'), __('Qty'), __('Production Status'), __('Withdrawals'),
				__('Consumption Status'), __('Delivery Status')
			], rows, 'so-progress-wo-table'));
		}).join('');
	}

	function procurement_history({ purchase_orders, purchase_receipts }) {
		const no_order = purchase_orders === null ? __('Purchase Orders unavailable') : __('No Purchase Order linked');
		const no_receipt = purchase_receipts === null ? __('Purchase Receipts unavailable') : __('No Purchase Receipt linked');
		const order_rows = (purchase_orders || []).map(order => {
			const receipts = order.receipts.length ? order.receipts : [null];
			return receipts.map((receipt, index) => `<tr>
				${index === 0 ? `
					<td rowspan="${receipts.length}">${render_procurement_document(order, 'purchase-order', order.schedule_date, __('Due {0}'))}</td>
					<td rowspan="${receipts.length}" class="text-right">${procurement_quantity(order)}</td>` : ''}
				<td>${receipt ? render_procurement_document(receipt, 'purchase-receipt', receipt.posting_date, __('Receipt date {0}')) : progress_message(no_receipt)}</td>
				<td class="text-right">${receipt ? procurement_quantity(receipt) : ''}</td>
			</tr>`).join('');
		}).join('');
		const receipt_rows = (purchase_receipts || []).map(receipt => `<tr>
			<td>${progress_message(receipt.is_direct ? __('Direct receipt') : __('Purchase Order unavailable'))}</td>
			<td></td>
			<td>${render_procurement_document(receipt, 'purchase-receipt', receipt.posting_date, __('Receipt date {0}'))}</td>
			<td class="text-right">${procurement_quantity(receipt)}</td>
		</tr>`).join('');
		const rows = order_rows + receipt_rows || `<tr>
			<td>${progress_message(no_order)}</td><td></td>
			<td>${progress_message(no_receipt)}</td><td></td>
		</tr>`;
		return progress_table([
			__('Purchase Order'), __('Ordered Qty'), __('Purchase Receipt'), __('Accepted Qty')
		], rows, 'so-progress-procurement-table');
	}

	function render_procurement_cards(items, procurement_rows) {
		return items.filter(item => procurement_rows.has(item.name)).map(item =>
			render_progress_card(item, procurement_history(procurement_rows.get(item.name)))
		).join('');
	}

	function render_procurement_dashboard(items, groups) {
		if (!groups.length) return progress_message(__('No procurement items or linked purchasing documents visible.'));
		const sources = new Map(items.map(row => [row.name, row]));
		const sum = (docs, field) => docs.filter(d => d.docstatus === 1)
			.reduce((total, d) => total + Number(d[field] || 0), 0);
		const cards = groups.map(([key, group]) => {
			const source = sources.get(key);
			const orders = group.purchase_orders || [];
			const standalone = group.purchase_receipts || [];
			const receipts = [...orders.flatMap(order => order.receipts), ...standalone];
			const received = sum(receipts, 'stock_qty');
			const open = sum(orders, 'open_qty');
			let status = __('No purchasing activity');
			if (open > 0) status = received > 0 ? __('Received · PO still open') : __('Awaiting receipt');
			else if (received > 0) status = __('Receipt recorded');
			else if (received < 0) status = __('Net returns');
			else if (receipts.some(d => d.docstatus === 1)) status = __('Net received is zero');
			else if (orders.some(d => d.docstatus === 1)) status = __('No open PO quantity');
			else if (orders.length || receipts.length) status = __('Draft');
			else if (!group.purchase_orders || !group.purchase_receipts) status = __('Limited visibility');
			const quantity = value => escape_progress_value(format_number(value)) + ' ' + escape_progress_value(group.stock_uom);
			const metric = (label, value, visible) => `<div><small class="text-muted">${label}</small>
				<strong class="d-block">${visible ? quantity(value) : __('Unavailable')}</strong></div>`;
			const details = source ? [__('SO Row #{0}', [source.idx]), strip_html(source.custom_particulars || '')]
				.filter(Boolean).map(escape_progress_value).join(' · ') : __('Linked to Sales Order');
			const history = orders.length || receipts.length ? `<details class="so-procurement-history">
				<summary>${__('Purchasing documents')}</summary>${procurement_history(group)}</details>` : '';
			return `<section class="so-progress-card"><div class="so-progress-card__meta">
				<div class="so-procurement-heading"><strong>${escape_progress_value(group.item_code)}</strong><span class="small text-muted">${status}</span></div>
				<div class="text-muted small">${details}</div></div><div class="so-procurement-metrics">
				${source && group.service_row ? metric(__('Required'), source.stock_qty, true) : ''}
				${metric(__('Ordered'), sum(orders, 'stock_qty'), group.purchase_orders)}
				${metric(__('Open on PO'), open, group.purchase_orders)}
				${metric(__('Received, net'), received, group.purchase_receipts)}
				${metric(__('Of which direct'), sum(standalone.filter(d => d.is_direct), 'stock_qty'), group.purchase_receipts)}
				</div>${history}</section>`;
		}).join('');
		return render_progress_section(__('Procurement overview'),
			`<p class="text-muted small">${__('Quantities use submitted documents and stock units. Received quantities include returns. Direct receipts leave linked PO balances open.')}</p>` + cards);
	}

	function render_procurement_document(doc, route, date, date_label) {
		const details = [doc.status ? __(doc.status) : '', date ? date_label.replace('{0}', frappe.datetime.str_to_user(date)) : '']
			.filter(Boolean).map(escape_progress_value).join(' · ');
		return `<a href="/app/${route}/${encodeURIComponent(doc.name)}" target="_blank"><strong>${escape_progress_value(doc.name)}</strong></a>
			<div class="text-muted small">${details}</div>`;
	}

	function procurement_quantity(doc) {
		return escape_progress_value([doc.qty, doc.uom].filter(value => value != null && value !== '').join(' '));
	}

	function escape_progress_value(value) {
		return frappe.utils.escape_html(String(value ?? ''));
	}

	function render_progress_card(item, content) {
		const safe = escape_progress_value;
		return `<section class="so-progress-card">
			<div class="so-progress-card__meta">
				<div class="so-progress-card__row">${__('SO Row #')}: ${safe(item.idx)}</div>
				<div class="so-progress-card__item">${__('Item Code')}: ${safe(item.item_code)}: ${safe(item.item_name)}</div>
				<div class="so-progress-card__particulars"><span>${__('Particulars')}:</span> ${safe(strip_html((item.custom_particulars || '').replace(/<img\b[^>]*>/gi, () => __('[Image]'))))}</div>
				<div class="so-progress-card__quantity">${__('Quantity')}: ${safe(item.qty)}</div>
			</div>
			${content}
		</section>`;
	}

	function progress_table(headings, rows, table_class) {
		return `<div class="so-progress-card__table-wrap">
				<table class="so-progress-table ${table_class}">
					<thead><tr>${headings.map(heading => `<th>${heading}</th>`).join('')}</tr></thead>
					<tbody>${rows}</tbody>
				</table>
			</div>`;
	}

	function get_work_order_production_status(wo, safe) {
		if (WO_CONCLUDED_STATES.includes(wo.workflow_state)) {
			return `<span class="status-concluded">${__('Production Concluded')}</span>`;
		}
		return safe(wo.workflow_state || '');
	}

	function get_work_order_delivery_status(wo, batch_delivery_by_work_order) {
		const balances = batch_delivery_by_work_order && batch_delivery_by_work_order[wo.name];
		const locations = [
			['qty', __('In Transit to Branch')],
			['consignment_qty', __('In Consignment')]
		];
		const location_statuses = locations
			.filter(([field]) => balances && Number(balances[field]) > 0)
			.map(([field, label]) => {
				const quantity = format_number(balances[field]);
				return `${label}\n${quantity} ${balances.stock_uom || ''} (${__('batch total')})`;
			});
		if (location_statuses.length) {
			return location_statuses.join('\n\n');
		}
		const status = wo.custom_bypass == 1
			? `${WO_IN_CLAIMING_STATUS} (${__('Bypassed')})`
			: (wo.workflow_state === WO_IN_CLAIMING_STATUS ? WO_IN_CLAIMING_STATUS : __('Not In Claiming'));
		return batch_delivery_by_work_order === null ? `${status}\n${__('Batch location status unavailable')}` : status;
	}

	function render_withdrawal_links(stock_entry_names, safe) {
		if (!stock_entry_names.length) return __('None');
		return stock_entry_names.map(name => {
			return `<a class="so-progress-withdrawal" href="/app/stock-entry/${encodeURIComponent(name)}" target="_blank">${safe(name)}</a>`;
		}).join('');
	}

	function progress_card_styles() {
		return `
			<style>
				.so-procurement-heading { display: flex; align-items: baseline; justify-content: space-between; gap: 12px; flex-wrap: wrap; }
				.so-procurement-metrics { display: grid; grid-template-columns: repeat(auto-fit,minmax(115px,1fr)); gap: 12px; padding: 12px 16px; }
				.so-procurement-history { border-top: 1px solid var(--border-color); }
				.so-procurement-history summary { cursor: pointer; padding: 9px 16px; color: var(--text-muted); }
				.so-progress-section > h4 { margin: 0 0 14px; }
				.so-progress-section--divider { border-top: 2px solid var(--border-color); margin-top: 24px; padding-top: 18px; }
				.so-progress-card { border: 1px solid var(--border-color); border-radius: var(--border-radius-md, 8px); margin: 0 0 18px; overflow: hidden; background: var(--card-bg, var(--fg-color)); }
				.so-progress-card__meta { padding: 14px 16px; border-bottom: 1px solid var(--border-color); background: var(--subtle-fg, var(--control-bg)); }
				.so-progress-card__meta > div + div { margin-top: 7px; }
				.so-progress-card__row { font-weight: 600; color: var(--text-muted); }
				.so-progress-card__item { font-size: 1.05em; font-weight: 600; color: var(--text-color); }
				.so-progress-card__particulars { white-space: pre-wrap; overflow-wrap: anywhere; color: var(--text-color); }
				.so-progress-card__particulars span, .so-progress-card__quantity { color: var(--text-muted); }
				.so-progress-card__table-wrap { overflow-x: auto; }
				.so-progress-table { width: 100%; min-width: 760px; table-layout: fixed; border-collapse: collapse; margin: 0; }
				.so-progress-table th, .so-progress-table td { padding: 9px 10px; vertical-align: top; text-align: left; white-space: normal; overflow-wrap: anywhere; border-bottom: 1px solid var(--border-color); }
				.so-progress-table th { color: var(--text-muted); background: var(--subtle-fg, var(--control-bg)); font-size: var(--text-xs); font-weight: 600; }
				.so-progress-wo-table th:nth-child(1) { width: 17%; }
				.so-progress-wo-table th:nth-child(2) { width: 7%; }
				.so-progress-wo-table th:nth-child(3) { width: 19%; }
				.so-progress-wo-table th:nth-child(4) { width: 18%; }
				.so-progress-wo-table th:nth-child(5) { width: 21%; }
				.so-progress-wo-table th:nth-child(6) { width: 18%; }
				.so-progress-procurement-table th:nth-child(2), .so-progress-procurement-table th:nth-child(4) { width: 16%; text-align: right; }
				.so-progress-table tbody tr:last-child td { border-bottom: 0; }
				.so-progress-table .text-right, .so-progress-table th:nth-child(2) { text-align: right; }
				.so-progress-wo-table .so-progress-delivery { white-space: pre-line; }
				.so-progress-withdrawal { display: block; width: fit-content; max-width: 100%; }
				.so-progress-withdrawal + .so-progress-withdrawal { margin-top: 3px; }
				.so-progress-empty { color: var(--text-muted); font-style: italic; margin: 0; }
				.status-concluded { color: var(--green-600, #28a745); font-weight: 600; }
				@media (max-width: 767px) {
					.so-progress-card__meta { padding: 12px; }
					.so-progress-table th, .so-progress-table td { padding: 8px; }
				}
			</style>`;
	}
	
	function render_outstanding_balance(frm) {
		if (frm.doc.docstatus === 1) {
			frappe.call({
				method: 'cardmasters_app.cardmasters_app.api.sales_order.get_sales_order_outstanding',
				args: { so_name: frm.doc.name },
				callback: function(r) {
					if (r.message !== undefined && r.message !== frm.doc.custom_outstanding_balance) {
						// Update locally and refresh UI without making the form dirty
						frm.doc.custom_outstanding_balance = r.message;
						frm.refresh_field('custom_outstanding_balance');
					}
				}
			});
		}
	}

	function render_customer_total_unpaid(frm) {
		const field = frm.get_field('custom_total_unpaid');
		if (!field?.$wrapper) return;

		field.$wrapper.empty().css('margin-bottom', '16px');
		if (!frm.doc.customer || !frm.doc.company) return;

		const customer = frm.doc.customer;
		const company = frm.doc.company;

		frappe.call({
			method: 'cardmasters_app.cardmasters_app.api.sales_order.get_customer_dashboard_balance',
			args: { customer, company },
			callback: function(r) {
				if (frm.doc.customer !== customer || frm.doc.company !== company) return;

				const info = r.message;
				if (!info) {
					field.$wrapper.text(__('No customer balance available for this company'));
					return;
				}

				const amount = Number(info.balance_amount) || 0;
				const amount_element = $('<strong>', {
					text: format_currency(amount, info.currency),
				});

				if (amount > 0) {
					amount_element.css('color', 'var(--red-600, #dc3545)');
				}

				field.$wrapper
					.empty()
					.append($('<span>', { text: `${__('Total Unpaid')}: ` }), amount_element);
			}
		});
	}

	function render_customer_sales_order_outstanding(frm) {
		const field = frm.get_field('custom_total_unpaid_sales_orders');
		if (!field?.$wrapper) return;

		field.$wrapper.empty().css('margin-bottom', '16px');
		if (!frm.doc.customer || !frm.doc.company) return;

		const customer = frm.doc.customer;
		const company = frm.doc.company;

		frappe.call({
			method: 'cardmasters_app.cardmasters_app.api.sales_order.get_customer_sales_order_outstanding',
			args: { customer, company },
			callback: function(r) {
				if (frm.doc.customer !== customer || frm.doc.company !== company) return;

				const amount = Number(r.message) || 0;
				const amount_element = $('<strong>', {
					text: format_currency(amount, frm.doc.currency),
				});

				if (amount > 0) {
					amount_element.css('color', 'var(--red-600, #dc3545)');
				}

				field.$wrapper
					.empty()
					.append($('<span>', { text: `${__('Total Unpaid Sales Orders')}: ` }), amount_element);
			}
		});
	}
	
	function validate_sales_partner(frm) {
		frappe.call({
			method: "frappe.client.get_value",
			args: {
				doctype: "Sales Channel",
				filters: { name: frm.doc.custom_sales_channel },
				fieldname: "has_sales_partner"
			},
			callback: function(response) {
				if (response.message) {
					let has_sales_partner = response.message.has_sales_partner;
					if (has_sales_partner){
						frm.set_df_property('sales_partner', 'reqd', 1);
					}else{
						frm.set_df_property('sales_partner', 'reqd', 0);
					}
				}
			}
		});
	}
	
	function set_grant(frm) {
		if (frm.doc.custom_grant) {
			frappe.db.get_value('Grant', frm.doc.custom_grant, 'available_balance', (r) => {
				if (r && r.available_balance !== undefined) {
					let available = r.available_balance;
					let color = (available < frm.doc.grand_total) ? 'red' : 'blue';
					frm.set_intro(`Current Grant Balance: ${format_currency(available)}`, color);
				}
			});
		} else {
			frm.set_intro(null);
		}
	}
	
	function set_declare_lost_button(frm) {
		if (frm.selected_workflow_action === 'Declare Lost') {
			
			// Return a Promise to pause the workflow execution until the dialog is handled
			return new Promise((resolve, reject) => {
				frappe.dom.unfreeze();
				frappe.prompt([
					{
						// Define the field inside the popup dialog
						label: 'Input Lost Reason',
						fieldname: 'custom_lost_reason',
						fieldtype: 'Link', // Can be Data, Text, Select, etc.
						options: 'Sales Order Lost Reason',
						reqd: 1 // 1 means mandatory, 0 means optional
					}
				],
				function(values){
					// 1. Set value on the form model (does NOT bypass server hooks)
					frm.set_value('custom_lost_reason', values.custom_lost_reason);
					
					// 2. Save the form so the value persists through the proper save lifecycle
					frm.save()
					.then(() => {
						// 3. Resolve the promise to let the workflow finish its transition
						resolve();
					})
					.catch(() => {
						frappe.msgprint(__('Failed to save to database.'));
						reject(); // Stop workflow if the save fails
					});
				},
				'Input Required', // Title of the Dialog Box
				'Submit' // Text on the Dialog Button
			);
			
			// If the user closes the dialog box without submitting, cancel the workflow action
			$('.frappe-control[data-fieldname="custom_lost_reason"]').closest('.modal').on('hidden.bs.modal', function() {
				reject(); 
			});
		});
	}
}

	function validate_project(frm) {
		if (frm.doc.project) {
			return;
		}
		
		let needs_project = frm.doc.items && frm.doc.items.some(item => item_requires_project(item, frm));
		
		// 3. If condition is met and we aren't already processing a prompt
		if (needs_project && !frm.doc.__project_creation_in_progress) {
			
			// Halt the standard save process so we can wait for user input
			frappe.validated = false; 
			
			// Show prompt to the user
			frappe.prompt([
				{
					// Adding an HTML field to display the message
					fieldtype: 'HTML',
					fieldname: 'instruction_message',
					options: '<div style="margin-bottom: 15px; font-size: 13px; color: var(--text-muted);">This Sales Order contains high-value items (100K+) or project-specific items.<br><br><b>A Project is required to proceed.</b> Please enter a unique name below to automatically create and link the project.</div>'
				},
				{
					label: 'Project Name',
					fieldname: 'project_name',
					fieldtype: 'Data',
					reqd: 1
				}
			], function(values){
				// ON CONFIRM: Set a flag to prevent infinite loops
				frm.doc.__project_creation_in_progress = true; 
				
				// Show a loading indicator
				frappe.show_progress('Creating Project', 50, 100, 'Please wait');
				
				// Create the Project document via API
				frappe.call({
					method: "cardmasters_app.cardmasters_app.api.sales_order.create_project_for_sales_order",
					args: {
						project_name: values.project_name,
						branch: frm.doc.branch
					},
					callback: function(r) {
						frappe.hide_progress();
						if (r.message) {
							// Link the newly created Project to the Sales Order
							frm.set_value('project', r.message);
							frappe.show_alert({message: `Project ${r.message} created and linked.`, indicator: 'green'});
							
							// Reset the flag right before saving so the system is clean
							frm.doc.__project_creation_in_progress = false;
							
							// Trigger the save process again
							frm.save();
						}
					},
					// ERROR HANDLER: Closes the loophole for duplicate names
					error: function(r) {
						frappe.hide_progress();
						// Reset flag if project creation fails so the prompt can trigger again
						frm.doc.__project_creation_in_progress = false; 
					}
				});
			}, 'Project Required', 'Create & Save');
		}
	}

	// This is a helper function to check items for projects
	function item_requires_project(item, frm) {
		// Called by check_project_and_proceed in set_update_items button, and validate_project function
		
		// 1. If the admin disabled the feature, immediately return false
		if (typeof PROJECT_AUTOMATION_DISABLED !== 'undefined' && PROJECT_AUTOMATION_DISABLED) {
			return false;
		}
		
		// 2. If the item is in the settings child table, immediately return true
		if (typeof PROJECT_ITEMS !== 'undefined' && PROJECT_ITEMS.includes(item.item_code)) {
			return true;
		}
		
		// 3. New logic: Check if the INDIVIDUAL ITEM's amount meets the threshold
		// Using item.amount (which is qty * rate for that specific row)
		let item_amount = item.amount || ((item.qty || 0) * (item.rate || 0)) || 0;
		
		return item_amount >= PROJECT_THRESHOLD;
	}

	function set_company_address_from_branch(frm) {
		if (frm.doc.docstatus === 1) {
			return;
		}

		if (!frm.doc.branch) {
			frm.set_value("company_address", "");
			frm.set_value("company_address_display", "");
			return;
		}

		frappe.db.get_value("Branch", frm.doc.branch, "custom_address", (r) => {
			if (r && r.custom_address) {
				frm.set_value("company_address", r.custom_address);
			} else {
				frm.set_value("company_address", "");
				frm.set_value("company_address_display", "");
			}
		});
	}

})();
