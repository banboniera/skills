def wheel_name(wheel):
    if wheel.get("product_mode") == "legacy":
        return wheel["product"]
    return wheel["model"]


def wheel_label(wheel):
    return wheel_name(wheel).strip()
