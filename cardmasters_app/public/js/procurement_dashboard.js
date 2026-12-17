frappe.provide("cardmasters.procurement");
(function() {
	function render_progress_section(title, content, divider = false) {
		return `<section class="so-progress-section ${divider ? 'so-progress-section--divider' : ''}">
			<h4>${title}</h4>
			${content}
		</section>`;
	}

	function progress_message(message) {
		return `<p class="so-progress-empty">${message}</p>`;
	}

	function procurement_history({ purchase_orders, purchase_receipts }) {
		const no_order = purchase_orders === null ? __('Redacted') : __('No Purchase Order linked');
		const no_receipt = purchase_receipts === null ? __('Redacted') : __('No Purchase Receipt linked');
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
			<td>${progress_message(receipt.is_direct ? __('Direct receipt') : __('Redacted'))}</td>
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

	function render_procurement_dashboard(groups, source_type = 'Sales Order') {
		if (!frappe.model.can_read('Purchase Order') && !frappe.model.can_read('Purchase Receipt')) return '';
		if (!groups.length) return progress_message(__('No procurement items or linked purchasing documents visible.'));
		const sum = (docs, field) => docs.filter(d => d.docstatus === 1)
			.reduce((total, d) => total + Number(d[field] || 0), 0);
		const cards = groups.map(([, group]) => {
			const source = group.source_row;
			const orders = group.purchase_orders || [];
			const standalone = group.purchase_receipts || [];
			const receipts = [...orders.flatMap(order => order.receipts), ...standalone];
			const received = sum(receipts, 'stock_qty');
			const open = sum(orders, 'open_qty');
			let status = __('No submitted purchasing activity');
			if (open > 0) status = received > 0 ? __('Received · PO still open') : __('Awaiting receipt');
			else if (received > 0) status = '';
			else if (received < 0) status = __('Net returns');
			else if (receipts.some(d => d.docstatus === 1)) status = __('Net received is zero');
			else if (orders.some(d => d.docstatus === 1)) status = __('No open PO quantity');
			if (!group.purchase_orders || !group.purchase_receipts) status = '';
			const quantity = value => escape_progress_value(format_number(value)) + ' ' + escape_progress_value(group.stock_uom);
			const metric = (label, value, visible) => `<div><dt>${label}</dt><dd>${visible ? quantity(value) : __('Redacted')}</dd></div>`;
			const source_label = source ? __('item {0}', [source.idx]) : __('Linked to {0}', [__(source_type)]);
			const particulars = strip_html(source?.custom_particulars || '').trim();
			const compact = Array.from(particulars.replace(/\s+/g, ' '));
			const preview_length = 80;
			const details = compact.length > preview_length
				? `<details class="proc-particulars small text-muted"><summary>
					<span class="proc-preview">${escape_progress_value(compact.slice(0, preview_length).join('').trimEnd())}<span aria-hidden="true">...</span><span class="sr-only"> ${__('Show full particulars')}</span></span>
					<span class="proc-full">${escape_progress_value(particulars)} <small>${__('Show less')}</small></span>
				</summary></details>`
				: `<div class="small text-muted">${escape_progress_value(compact.join(''))}</div>`;
			const history = orders.length || receipts.length ? `<details class="proc-disclosure">
				<summary>${__('View orders and receipts')}</summary>${procurement_history(group)}</details>` : '';
			return `<article class="proc-entry"><div class="proc-overview">
				<header><strong>${escape_progress_value(group.item_code)}</strong>
				<small class="text-muted">${escape_progress_value(source_label)}</small>
				${details}${status ? `<div class="proc-status">${status}</div>` : ''}</header>
				<dl class="proc-metrics">
				${metric(__('Ordered'), sum(orders, 'stock_qty'), group.purchase_orders)}
				${metric(__('Received'), received, group.purchase_receipts)}
				</dl></div>${history}</article>`;
		}).join('');
		return render_progress_section(__('Procurement overview'),
			`<p class="text-muted small">${__('Received shows accepted stock units less supplier returns, including direct purchases. Current stock may differ.')}</p>` + cards);
	}

	function load_subcontracting(source_type, source_name) {
		if (!frappe.model.can_read('Purchase Order')) return null;
		return frappe.xcall('cardmasters_app.cardmasters_app.api.subcontracting.get_procurement',
			{ source_type, source_name }).catch(() => null);
	}

	function render_subcontracting(orders) {
		if (orders == null) return '';
		function item_quantities(items) {
			return (items || []).map(row =>
				`<div>${escape_progress_value(row.item_code)} · ${procurement_quantity(row)}</div>`).join('');
		}
		function work_order_details(wo) {
			const quantity = procurement_quantity({ qty: wo.qty, uom: wo.stock_uom });
			return `<div>${__('Work Order')} <a href="/app/work-order/${encodeURIComponent(wo.name)}" target="_blank"><strong>${escape_progress_value(wo.name)}</strong></a>
				· ${escape_progress_value(wo.production_item)} · ${__('Planned Qty')} ${quantity}</div>`;
		}
		function activity(docs, route, empty) {
			if (!docs?.length) return progress_message(empty);
			return docs.map(doc => {
				const status = route === 'stock-entry'
					? [__('Submitted'), doc.is_return ? __('Return') : ''].filter(Boolean).join(' · ')
					: doc.status;
				return `<div class="so-subcontracting-document">
					${render_procurement_document({ ...doc, status }, route, doc.posting_date, __('Posted {0}'))}
					${item_quantities(doc.materials)}</div>`;
			}).join('');
		}
		const cards = (orders || []).map(po => {
			const legacy = po.is_old_subcontracting_flow;
			const work_orders = po.custom_work_order
				? [po.work_order].filter(Boolean)
				: [...new Map(po.orders.filter(order => order.work_order)
					.map(order => [order.work_order.name, order.work_order])).values()];
			const rows = (legacy ? [po] : (po.orders.length ? po.orders : [null])).map(order => {
				const transfers = order?.transfers || [];
				const receipts = order?.receipts || [];
				return `<div class="proc-order">
					<div class="proc-document"><div>${legacy ? progress_message(__('Legacy subcontracting flow')) : order
						? render_procurement_document(order, 'subcontracting-order', order.schedule_date, __('Due {0}'))
						: progress_message(__('No linked order visible'))}</div>
					<div><small class="text-muted">${__('Ordered items')}</small>${item_quantities((order || po).ordered_items)}</div></div>
					<details class="proc-disclosure"><summary>${__('Material transfers ({0})', [transfers.length])} · ${__('Receipts ({0})', [receipts.length])}</summary>
					<div class="proc-activity"><div><strong>${__('Material transfers')}</strong>${activity(transfers, 'stock-entry', __('No material transfers visible'))}</div>
					<div><strong>${__('Receipts')}</strong>${activity(receipts, legacy ? 'purchase-receipt' : 'subcontracting-receipt', __('No receipts visible'))}</div></div></details>
				</div>`;
			}).join('');
			return `<article class="proc-entry"><header class="proc-document">
				<div><strong>${escape_progress_value(po.supplier || __('Redacted'))}</strong>
				<div>${render_procurement_document(po, 'purchase-order', po.schedule_date, __('Due {0}'))}</div></div>
				<div class="small">${work_orders.map(work_order_details).join('') || progress_message(__('No linked Work Order visible'))}</div>
				</header>${rows}</article>`;
		}).join('');
		return render_progress_section(__('Subcontracted Purchase Orders'), cards || progress_message(__('No subcontracted Purchase Orders visible.')), true);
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

	function progress_table(headings, rows, table_class) {
		return `<div class="so-progress-card__table-wrap">
				<table class="so-progress-table ${table_class}">
					<thead><tr>${headings.map(heading => `<th>${heading}</th>`).join('')}</tr></thead>
					<tbody>${rows}</tbody>
				</table>
			</div>`;
	}

	function progress_card_styles() {
		return `
			<style>
				.proc-entry { padding: 14px 0; overflow-wrap: anywhere; }
				.proc-entry + .proc-entry { border-top: 1px solid var(--border-color); }
				.proc-overview { display: flex; flex-wrap: wrap; align-items: baseline; gap: 10px 24px; }
				.proc-overview header { flex: 1 1 210px; min-width: 0; }
				.proc-particulars summary { cursor: pointer; list-style: none; }
				.proc-particulars summary::-webkit-details-marker { display: none; }
				.proc-particulars .proc-full, .proc-particulars[open] .proc-preview { display: none; }
				.proc-particulars[open] .proc-full { display: inline; white-space: pre-line; }
				.proc-status { margin-top: 3px; font-size: var(--text-sm); }
				.proc-metrics { display: flex; flex: 2 1 420px; flex-wrap: wrap; gap: 8px 18px; margin: 0; }
				.proc-metrics dt { color: var(--text-muted); font-size: var(--text-xs); font-weight: 400; }
				.proc-metrics dd { font-weight: 600; margin: 2px 0 0; font-variant-numeric: tabular-nums; }
				.proc-disclosure > summary { cursor: pointer; color: var(--text-muted); font-size: var(--text-sm); padding: 6px 0; width: fit-content; }
				.proc-disclosure > summary:hover, .proc-disclosure > summary:focus-visible { color: var(--text-color); }
				.proc-document, .proc-activity { display: flex; flex-wrap: wrap; align-items: baseline; gap: 4px 24px; justify-content: space-between; }
				.proc-order, .proc-activity { margin: 8px 0 0; padding-left: 14px; border-left: 2px solid var(--border-color); }
				.proc-activity > div { flex: 1 1 200px; }
				.proc-activity strong { font-size: var(--text-sm); }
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
				.so-subcontracting-document + .so-subcontracting-document { margin-top: 10px; }
				.so-subcontracting-table th:nth-child(2) { text-align: left; }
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
	Object.assign(cardmasters.procurement, {
		render_progress_section, progress_message, escape_progress_value, progress_table,
		progress_card_styles, render_procurement_dashboard, load_subcontracting, render_subcontracting,
	});
})();
