"""Template helpers for the songbook UI."""

from django import template

register = template.Library()


@register.filter
def czplural(count, forms):
    """Czech plural: pick one of three forms by *count*.

    Czech has three number forms — 1 *píseň*, 2–4 *písně*, 0 and 5+ *písní* —
    which Django's built-in ``pluralize`` cannot express: it takes at most a
    ``singular,plural`` pair and silently returns an empty string when handed a
    third. Usage::

        {{ n }} {{ n|czplural:"píseň,písně,písní" }}
    """
    try:
        one, few, many = (part.strip() for part in forms.split(","))
    except ValueError:
        return ""
    try:
        count = int(count)
    except (TypeError, ValueError):
        return many
    if count == 1:
        return one
    if 2 <= count <= 4:
        return few
    return many
