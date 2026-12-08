def view_customer_order_files(order, active_grant):
    if not active_grant.includes(order.customer_id, order.vehicle_id):
        return []
    return [file for file in order.files if file.confirmed and file.shared]
