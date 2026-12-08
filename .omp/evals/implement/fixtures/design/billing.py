def view_row(profile_id, label, customer_id):
    return {"profile_id": profile_id, "label": label, "customer": {"id": customer_id}}


def customer_profiles(customer_id, billing_profiles):
    return [view_row(profile_id, label, customer_id) for profile_id, label in billing_profiles]


def transaction_choices(billing_profiles):
    return [view_row(profile_id, label, customer_id)
            for profile_id, label, customer_id in billing_profiles]
