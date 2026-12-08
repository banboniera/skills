def issue_invoice(customer, bill_to, invoices):
    # Optional saved profile or a one-off bill-to payload supply the same snapshot.
    invoices.insert(customer.id, bill_to.tax_id, bill_to.name, bill_to.address)
