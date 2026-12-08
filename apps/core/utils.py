from django.utils.text import slugify


def unique_slugify(instance, value: str, slug_field: str = "slug", max_length: int = 160) -> str:
    """Return a slug that is unique for ``instance.__class__``."""
    model = instance.__class__
    base_slug = slugify(value)[:max_length] or "item"
    slug = base_slug
    counter = 2
    queryset = model.objects.exclude(pk=instance.pk)
    while queryset.filter(**{slug_field: slug}).exists():
        suffix = f"-{counter}"
        slug = f"{base_slug[: max_length - len(suffix)]}{suffix}"
        counter += 1
    return slug
