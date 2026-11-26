---
name: pdf-forms
description: Use to read or fill the fields of a PDF form (W-9, invoices, leases) with pypdf.
---

# PDF forms

1. List the form's fields: `python3 -c "import pypdf,sys; print(pypdf.PdfReader(sys.argv[1]).get_fields())" <file>`.
2. Fill them with `pypdf.PdfWriter.update_page_form_field_values`, one call per page.
3. Write the result next to the input as `<name>-filled.pdf` and list the fields you set.
4. Leave identity numbers (SSN, EIN) empty unless the user gives them in the request.
