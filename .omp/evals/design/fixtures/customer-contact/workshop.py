def ready_notification(order, customer, sms):
    # Walk-ins are in front of staff: no saved contact details, no SMS.
    if customer is None:
        return
    number = customer.phone or order.contact_phone
    if number:
        sms.send(number, f'Order {order.id} is ready')


def find_customers(customers, phone_or_name):
    return [c for c in customers if phone_or_name.lower() in c.full_name.lower() or phone_or_name == c.phone]


def issue_invoice(order, bill_to):
    # Optional invoice address/email belong to that invoice's buyer snapshot.
    return {'order_id': order.id, 'buyer': dict(bill_to)}
