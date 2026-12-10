"""The category a file names for a row, matched to the person's own categories.

An import used to store the file's category text as it was, so it never matched the person's categories: "🍜 Food" is not
"Food", and a category the person never had ("Hair") was on the expenses but not in their list, so the expense form did
not offer it and no budget could be set on it. Now a file category is matched to an existing category ignoring case,
emoji and stray spaces, and one that matches nothing becomes a new category of theirs.
"""
import unicodedata
from collections import Counter

_STRIPPED_CATEGORIES = {'So', 'Sk', 'Cf', 'Zs', 'Cc'}      # emoji and other symbols, joiners, spaces, control characters
_STRIPPED_CHARS = {'️', '︎', '‍'}            # variation selectors and the joiner inside emoji sequences
MAX_NAME = 255


def _strippable(char):
    return char in _STRIPPED_CHARS or unicodedata.category(char) in _STRIPPED_CATEGORIES


def clean_name(text):
    """The name without emoji and spaces round it, spaces inside it collapsed. '' when nothing is left."""
    text = ' '.join(str(text or '').split())
    start, end = 0, len(text)
    while start < end and _strippable(text[start]):
        start += 1
    while end > start and _strippable(text[end - 1]):
        end -= 1
    return text[start:end].strip()[:MAX_NAME]


def match_key(text):
    return clean_name(text).casefold()


class CategoryMatcher:
    """Resolves file categories against a person's existing category names, remembering the ones that are new."""

    def __init__(self, existing_names):
        self.existing = {}
        for name in existing_names:
            self.existing.setdefault(match_key(name), name)
        self.new = {}                                   # key -> the name it will be created under, first spelling wins

    def resolve(self, raw):
        """The category to use for `raw`: an existing one, or a new name (noted for creating). None when the text has
        no name in it (empty, or only emoji)."""
        key = match_key(raw)
        if not key:
            return None
        if key in self.existing:
            return self.existing[key]
        if key not in self.new:
            self.new[key] = clean_name(raw)
        return self.new[key]

    def new_names_by_use(self, used):
        """The new names that were used, most used first (so a plan that unlocks only some categories unlocks
        the ones the person uses most). `used` is the category of every row that will be imported."""
        new_names = set(self.new.values())
        counts = Counter(name for name in used if name in new_names)
        return sorted(counts.items(), key=lambda item: (-item[1], item[0].casefold()))


def split_by_plan(user, existing_count, new_names):
    """(usable, locked): of the new categories, in the order they will be created, the ones the plan lets the person
    pick and the ones it locks. Everything is usable on a plan with no cap."""
    _cap, room = plan_room(user, existing_count)
    if room is None:
        return list(new_names), []
    return list(new_names)[:room], list(new_names)[room:]


def create_categories(user, names):
    """Create these categories for the person, in order, skipping any they already have. Not limited by the plan: the plan
    decides which of them can be picked (the first ones). Returns the names that were created."""
    from ..models import Category

    have = {match_key(name) for name in Category.objects.filter(user=user).values_list('name', flat=True)}
    created = []
    for name in names:
        if match_key(name) in have:
            continue
        Category.objects.create(user=user, name=name)
        have.add(match_key(name))
        created.append(name)
    return created


def plan_room(user, existing_count):
    """(allowed, how many more can be used): `allowed` is the plan's category cap or None for no cap."""
    from finance_tracker.plans import get_limit

    cap = get_limit(user.profile.active_tier, 'budget_categories')
    if cap is None or cap == -1:
        return None, None
    return cap, max(0, cap - existing_count)
