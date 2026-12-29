from django import template

from expenses.family.presenters import display_name, initials

register = template.Library()


@register.filter
def member_initials(user):
    return initials(user)


@register.filter
def member_name(user):
    return display_name(user)


@register.filter
def get_item(mapping, key):
    return mapping.get(key)


@register.filter
def all_on(rows):
    """Whether every account row of a group is on the emergency sheet."""
    return all(row['on'] for row in rows)
