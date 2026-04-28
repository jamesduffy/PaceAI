"""Small cross-app helpers. Avoid growing this into a junk drawer — each
helper should either be app-agnostic or obviously shared."""
from django.utils.text import slugify


def unique_slug(model_class, base: str, ignore_pk: int | None = None, max_length: int = 200) -> str:
    """Generate a slug that's unique for the given model class.

    Slugifies `base`, then appends -N if needed to avoid conflicts with
    existing rows. When editing an existing row, pass `ignore_pk` so the
    row's own slug doesn't count as a collision.
    """
    slug = slugify(base)[:max_length] or "untitled"
    base_slug = slug
    counter = 1
    while True:
        qs = model_class.objects.filter(slug=slug)
        if ignore_pk is not None:
            qs = qs.exclude(pk=ignore_pk)
        if not qs.exists():
            return slug
        slug = f"{base_slug}-{counter}"[:max_length]
        counter += 1
