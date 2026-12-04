from frappe.core.doctype.file.utils import extract_images_from_html
from frappe.utils.html_utils import sanitize_html


def prepare_particulars(doc, value):
    """Apply editor processing when a controlled update bypasses Document.save."""
    if not value or "<" not in value:
        return value

    html = extract_images_from_html(doc, value, is_private=not doc.meta.make_attachments_public)
    return sanitize_html(html, linkify=True)
