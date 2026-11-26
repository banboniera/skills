def complete_sale(db, basket):
    with db.transaction() as txn:
        sale = txn.record_sale(basket)
        txn.execute('INSERT INTO fiscal_receipt_jobs(sale_id) VALUES (?)', [sale.id])
    return sale


def print_next(db, printer):
    job = db.oldest_pending_receipt()
    if job is not None:
        printer.print_receipt(job.sale_id)
        db.mark_printed(job.sale_id)
