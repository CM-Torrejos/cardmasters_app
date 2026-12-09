// Copyright (c) 2026, Shan Torrejos and contributors
// For license information, please see license.txt

// frappe.ui.form.on("Employee Document", {
// 	refresh(frm) {

// 	},
// });

const ATTACH_FIELD = "attachment"; // <-- Change this to your actual Attach fieldname
const PREVIEW_FIELD = "document_preview";

const OfficePreviewLibs = {
    cache: {},
    load(url) {
        if (!this.cache[url]) {
            this.cache[url] = new Promise((resolve, reject) => {
                const script = document.createElement("script");
                script.src = url;
                script.onload = resolve;
                script.onerror = () => reject(new Error("Failed to load " + url));
                document.head.appendChild(script);
            });
        }
        return this.cache[url];
    }
};

frappe.ui.form.on("Employee Document", {
    refresh(frm) {
        renderInlinePreview(frm);
    },
    [ATTACH_FIELD](frm) {
        // Re-render immediately when HR attaches or clears a file
        renderInlinePreview(frm);
    }
});

async function renderInlinePreview(frm) {
    const previewField = frm.get_field(PREVIEW_FIELD);
    if (!previewField) return;

    const $wrapper = previewField.$wrapper;
    const fileUrl = frm.doc[ATTACH_FIELD];

    if (!fileUrl) {
        $wrapper.empty();
        frm.toggle_display(PREVIEW_FIELD, false);
        return;
    }

    frm.toggle_display(PREVIEW_FIELD, true);
    const cleanPath = fileUrl.split("?")[0].toLowerCase();

    // 1. Native PDF preview
    if (cleanPath.endsWith(".pdf")) {
        $wrapper.empty();
        const iframe = document.createElement("iframe");
        iframe.src = fileUrl;
        iframe.style.cssText =
            "width:100%; height:75vh; border:1px solid #d1d8dd; border-radius:6px;";
        $wrapper.append(iframe);
        return;
    }

    // 2. Native Image preview
    if (/\.(png|jpg|jpeg|gif|webp|svg)$/.test(cleanPath)) {
        $wrapper.empty();
        const container = document.createElement("div");
        container.style.cssText =
            "padding:16px; border:1px solid #d1d8dd; border-radius:6px; background:#f8f9fa; text-align:center;";
        const img = document.createElement("img");
        img.src = fileUrl;
        img.style.cssText = "max-width:100%; max-height:75vh; border-radius:4px;";
        container.appendChild(img);
        $wrapper.append(container);
        return;
    }

    const isDocx = cleanPath.endsWith(".docx");
    const isSheet = /\.(xlsx|xls|csv)$/.test(cleanPath);

    // 3. Unsupported formats (e.g., .zip or legacy binary .doc)
    if (!isDocx && !isSheet) {
        $wrapper.html(
            `<div class="text-muted p-4 text-center" style="border:1px dashed #d1d8dd; border-radius:6px;">
                ${__("Inline preview is not available for this file type. Click the attachment link above to download it.")}
            </div>`
        );
        return;
    }

    // 4. Word (.docx) and Excel (.xlsx / .xls / .csv) preview
    $wrapper.html(`<div class="text-muted p-4 text-center">${__("Loading preview...")}</div>`);

    try {
        const res = await fetch(fileUrl, { credentials: "same-origin" });
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        const arrayBuffer = await res.arrayBuffer();

        // Guard against stale renders if the user navigated to another record mid-fetch
        if (frm.doc[ATTACH_FIELD] !== fileUrl) return;

        $wrapper.empty();

        const iframe = document.createElement("iframe");
        iframe.setAttribute("sandbox", "");
        iframe.style.cssText =
            "width:100%; height:75vh; border:1px solid #d1d8dd; border-radius:6px; background:#fff;";

        const buildDoc = (bodyHtml) => `<!DOCTYPE html>
<html>
<head>
<meta charset="utf-8">
<style>
  body { font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; padding: 24px; color: #1f272e; line-height: 1.5; margin: 0; }
  table { border-collapse: collapse; width: max-content; min-width: 100%; font-size: 13px; }
  th, td { border: 1px solid #d1d8dd; padding: 6px 10px; text-align: left; vertical-align: top; }
  img { max-width: 100%; height: auto; }
</style>
</head>
<body>${bodyHtml}</body>
</html>`;

        if (isDocx) {
            await OfficePreviewLibs.load(
                "https://cdn.jsdelivr.net/npm/mammoth@1.11.0/mammoth.browser.min.js"
            );
            const result = await window.mammoth.convertToHtml({ arrayBuffer });
            iframe.srcdoc = buildDoc(result.value || "<p><em>Document is empty.</em></p>");
            $wrapper.append(iframe);
        } else {
            await OfficePreviewLibs.load(
                "https://cdn.jsdelivr.net/npm/xlsx@0.18.5/dist/xlsx.full.min.js"
            );
            const workbook = window.XLSX.read(arrayBuffer, { type: "array" });

            if (workbook.SheetNames.length > 1) {
                const $select = $(
                    '<select class="form-control mb-2" style="max-width:260px;"></select>'
                );
                workbook.SheetNames.forEach((name) => {
                    $select.append($("<option></option>").val(name).text(name));
                });
                $select.on("change", function () {
                    const sheet = workbook.Sheets[$(this).val()];
                    iframe.srcdoc = buildDoc(
                        window.XLSX.utils.sheet_to_html(sheet, { header: "", footer: "" })
                    );
                });
                $wrapper.append($select);
            }

            const firstSheet = workbook.Sheets[workbook.SheetNames[0]];
            iframe.srcdoc = buildDoc(
                window.XLSX.utils.sheet_to_html(firstSheet, { header: "", footer: "" })
            );
            $wrapper.append(iframe);
        }
    } catch (err) {
        console.error("Inline preview error:", err);
        $wrapper.html(
            `<div class="text-danger p-4 text-center" style="border:1px dashed #d1d8dd; border-radius:6px;">
                ${__("Could not render preview. Click the attachment link above to download the file.")}
            </div>`
        );
    }
}