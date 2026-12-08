def display_name(customer):
    return customer["name"].strip()


def lookup(customers, term):
    key = term.casefold()
    return [c for c in customers if any(key in c[field].casefold()
                                       for field in ("name", "phone", "plate", "email"))]


def list_vehicles(vehicles, brand_id=None, model_id=None):
    if brand_id is not None and model_id is not None:
        raise ValueError("brand_id and model_id are mutually exclusive")
    return [v for v in vehicles if (brand_id is None or v["brand_id"] == brand_id)
            and (model_id is None or v["model_id"] == model_id)]
