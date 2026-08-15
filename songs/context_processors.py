from django.conf import settings


def site(request):
    """Expose the songbook's display name to every template."""
    return {"SITE_NAME": getattr(settings, "SITE_NAME", "Zpěvník")}
