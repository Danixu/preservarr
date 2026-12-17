from django.utils.text import slugify


def unique_slug_from(
    value: str,
    is_taken,
    *,
    max_length: int = 160,
    fallback: str = "item",
) -> str:
    """Return a slugified value that is not rejected by ``is_taken``."""
    base = slugify(value or "")[:max_length] or fallback
    slug = base
    counter = 2
    while is_taken(slug):
        suffix = f"-{counter}"
        slug = f"{base[: max_length - len(suffix)]}{suffix}"
        counter += 1
    return slug


def unique_slugify(instance, value: str, slug_field: str = "slug", max_length: int = 160) -> str:
    """Return a slug that is unique for ``instance.__class__``."""
    queryset = instance.__class__.objects.exclude(pk=instance.pk)
    return unique_slug_from(
        value,
        lambda slug: queryset.filter(**{slug_field: slug}).exists(),
        max_length=max_length,
    )
