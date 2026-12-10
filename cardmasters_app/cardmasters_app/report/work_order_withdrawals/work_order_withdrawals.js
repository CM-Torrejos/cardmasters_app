frappe.query_reports["Work Order Withdrawals"] = {
    filters: [{
        fieldname: "withdrawal_user",
        label: __("Withdrawal Created By"),
        fieldtype: "Link",
        options: "User",
    }, {
        fieldname: "operations",
        label: __("Operations"),
        fieldtype: "MultiSelectList",
        placeholder: __("Operations (All)"),
        get_data() {
            return [
                "DIRECT TO FILM", "LARGE FORMAT PRINTING", "UV DIRECT TO FILM", "UV FLATBED",
                "UV ROLL TO ROLL", "UV STICKER PRINTING", "TARPAULIN PRINTING", "FOIL STAMP",
            ].map(value => ({ value, description: "" }));
        },
    }],

    onload() {
        frappe.dom.set_style(`
            body[data-route="query-report/Work Order Withdrawals"] #page-query-report
                :is(.page-head > .container, .container.page-body) {
                width: 100%;
                max-width: none;
            }
            .withdrawals-single-order-balay {
                background-color: var(--green-100);
                border-radius: 3px;
                padding: 0 3px;
            }
            .withdrawals-single-order-balay, .withdrawals-single-order-balay a {
                color: var(--green-800);
            }
        `, "work-order-withdrawals-page-width");
    },

    after_datatable_render(table) {
        // Use the report's column widths as proportions. Measure inside the
        // scroll pane so a vertical scrollbar never pushes Operations out of view.
        const columns = table.datamanager.getColumns();
        const weights = columns.map(column => Number(column.width));
        const total = weights.reduce((sum, width) => sum + width, 0);
        const pane = table.bodyScrollable;
        let lastWidth;
        const fit = () => {
            if (!pane.clientWidth || pane.clientWidth === lastWidth) return;
            lastWidth = pane.clientWidth;
            // Keep the sheet legible on phones, where horizontal scrolling is useful.
            const available = Math.max(800, lastWidth) - columns.length - 1;
            columns.forEach((column, index) => {
                column.width = Math.floor(available * weights[index] / total);
            });
            table.style.refreshColumnWidth();
        };
        table.withdrawalWidthObserver?.disconnect();
        fit();
        const observer = new ResizeObserver(() => requestAnimationFrame(fit));
        observer.observe(pane);
        if (!table.withdrawalWidthObserver) {
            table.on("onDestroy", () => table.withdrawalWidthObserver.disconnect());
        }
        table.withdrawalWidthObserver = observer;
    },

    formatter(value, row, column, data, default_formatter) {
        if (column.fieldname === "balay" && value) {
            return value.split("\n").map(name => {
                const entry = "• " + frappe.utils.get_form_link("Balay", name, true, frappe.utils.escape_html(name));
                return data?.single_order_balays?.includes(name)
                    ? `<span class="withdrawals-single-order-balay">${entry}</span>` : entry;
            }).join("<br>");
        }
        if (column.fieldtype === "Link") return default_formatter(value, row, column, data);
        return frappe.utils.escape_html(value).replace(/\r?\n/g, "<br>");
    },

    get_datatable_options(options) {
        // The default virtual scroller positions rows at a fixed height. Let the
        // browser lay out the native grid rows at their actual wrapped height.
        class WrappedRows {
            constructor(table) {
                this.table = table;
                table.style.setStyle(".dt-scrollable .dt-row", { height: "auto" });
                table.style.setStyle(".dt-header .dt-row-header", { height: "auto" });
                table.style.setStyle(".dt-row .dt-cell", { height: "auto", textAlign: "left" });
                table.style.setStyle(".dt-row .dt-cell__content", {
                    height: "auto", whiteSpace: "normal", overflowWrap: "anywhere",
                    textAlign: "left", textOverflow: "clip",
                });
                table.style.setStyle(".dt-scrollable", { width: "100% !important", overflowY: "auto !important" });
            }

            render() {
                this.renderRows(this.table.datamanager.getRowsForView());
                this.table.setDimensions();
            }

            renderRows(rows) {
                const { bodyScrollable, datamanager, rowmanager } = this.table;
                const indices = new Set(rows.map(row => row.meta.rowIndex));
                this.visibleRowIndices = datamanager.rowViewOrder.filter(index => indices.has(index));
                this.visibleRows = this.visibleRowIndices.map(index => datamanager.getRow(index));
                this.table.noData = !rows.length;
                bodyScrollable.innerHTML = this.visibleRows.map(row =>
                    rowmanager.getRowHTML(row, row.meta)
                ).join("") || frappe.utils.escape_html(__("No Data"));
            }

            showToastMessage(message, seconds) {
                frappe.show_alert(message, seconds);
            }

            clearToastMessage() {}
        }

        return { ...options, serialNoColumn: false, checkboxColumn: false,
            overrideComponents: { BodyRenderer: WrappedRows } };
    },
};
