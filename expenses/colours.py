"""The colour themes a person can choose from (Settings > Profile > Colours). The colours themselves are set in static/style.css
("Colour themes"); here are their names and the few values the picker's small drawings and the phone's status bar need.
tests/test_colour_themes.py keeps the two in step."""
from collections import namedtuple

from django.utils.translation import gettext_lazy as _

FOREST = 'forest'
Look = namedtuple('Look', 'button page card line')
Colours = namedtuple('Colours', 'key name day night')

THEMES = [
    Colours(FOREST, _('Default'), Look('#0f7657', '#faf8f5', '#ffffff', '#e8e5de'), Look('#0f7657', '#151513', '#1e1e1b', '#34342f')),
    Colours('ocean', _('Ocean'), Look('#1f5e99', '#f4f7fb', '#ffffff', '#dbe4ee'), Look('#2c72b5', '#11151a', '#191f26', '#2f3944')),
    Colours('violet', _('Violet'), Look('#5d4a9c', '#f8f6fc', '#ffffff', '#e2dcef'), Look('#7560bf', '#15131a', '#1e1b26', '#373143')),
    Colours('berry', _('Berry'), Look('#8f3b6b', '#fcf6f9', '#ffffff', '#ecdbe4'), Look('#ac4c84', '#191316', '#231b1f', '#3e3138')),
    Colours('coffee', _('Coffee'), Look('#77532f', '#faf5ec', '#ffffff', '#e6dac8'), Look('#916a41', '#181410', '#221c17', '#3b3229')),
    Colours('graphite', _('Graphite'), Look('#3d4b5c', '#f6f7f8', '#ffffff', '#dfe2e6'), Look('#5b6d83', '#131416', '#1c1e21', '#33373c')),
]
BY_KEY = {theme.key: theme for theme in THEMES}
CHOICES = [(theme.key, theme.name) for theme in THEMES]


def colours_context(request):
    """The person's theme for the page: nothing for Forest, which is how the app looks without one. (The profile is already loaded.)"""
    user = getattr(request, 'user', None)
    if user is None or not user.is_authenticated:
        return {}
    profile = getattr(user, 'profile', None)
    theme = BY_KEY.get(getattr(profile, 'colour_theme', FOREST))
    return {'colours': theme} if theme and theme.key != FOREST else {}
