import re


def slugify(text: str, max_length: int | None = None) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return slug[:max_length] if max_length else slug
