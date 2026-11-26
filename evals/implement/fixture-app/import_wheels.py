from catalog import wheel_label


def import_one(row):
    wheel = {"model": row["model"], "product_mode": row.get("product_mode", "model")}
    if wheel["product_mode"] == "legacy":
        wheel["product"] = row["product"]
    return {"name": wheel_label(wheel), "wheel": wheel}
