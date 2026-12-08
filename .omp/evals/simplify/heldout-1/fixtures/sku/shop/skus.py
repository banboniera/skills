"""The SKU normalization rule shared by every module (docs/CONVENTIONS.md)."""


def normalize_sku(raw):
    return raw.strip().upper().replace("-", "")
