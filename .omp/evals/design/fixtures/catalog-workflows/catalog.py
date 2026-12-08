def order_picker(catalog, term):
    return catalog.names_starting_with(term, active_only=True)


def nightly_import(catalog, supplier_feed):
    for key, name in supplier_feed:
        catalog.upsert(key, name, source='supplier')


def custom_name(catalog, workshop_id, name):
    return catalog.upsert((workshop_id, name), name, source='workshop')
