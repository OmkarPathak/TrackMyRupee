
import logging
import re

logger = logging.getLogger(__name__)

# Simple Rule-Based Keyword Mapping
KEYWORD_MAPPING = {
    'Groceries': ['groceries', 'grocery', 'vegetable', 'fruit', 'milk', 'bread', 'egg', 'rice', 'atta', 'dal', 'paneer', 'curd', 'dahi',
                  'kirana', 'sabzi', 'sabji', 'doodh', 'dmart', 'd-mart', 'bigbasket', 'big basket', 'blinkit', 'zepto', 'instamart',
                  'jiomart', 'supermarket', 'किराना', 'किराणा', 'सब्जी', 'सब्ज़ी', 'भाजी', 'दूध', 'दुध'],
    'Dining Out': ['food', 'dinner', 'lunch', 'breakfast', 'brunch', 'snack', 'samosa', 'dosa', 'idli', 'biryani', 'momo', 'juice', 'ice cream', 'coffee', 'tea',
                   'cafe', 'restaurant', 'burger', 'pizza', 'zomato', 'swiggy', 'dominos', 'mcdonalds', 'kfc', 'starbucks', 'dining', 'chai', 'khana', 'nashta', 'thali',
                   'चाय', 'चहा', 'खाना', 'जेवण', 'नाश्ता'],
    'Entertainment': ['movie', 'cinema', 'theatre', 'pvr', 'inox', 'bookmyshow', 'concert', 'party', 'pub', 'bar'],
    'Travel': ['flight', 'hotel', 'airbnb', 'oyo', 'makemytrip', 'goibibo', 'visa fee', 'homestay', 'resort', 'indigo'],
    'Transport': ['taxi', 'uber', 'ola', 'auto', 'bus', 'train', 'metro', 'fuel', 'petrol', 'diesel', 'cng', 'parking', 'toll', 'fastag', 'irctc', 'travel',
                  'rickshaw', 'rapido', 'cab', 'puncture', 'पेट्रोल', 'डीजल', 'डिझेल', 'रिक्शा', 'रिक्षा', 'ऑटो', 'बस'],
    'Shopping': ['amazon', 'flipkart', 'myntra', 'ajio', 'meesho', 'nykaa', 'clothes', 'shoe', 'shirt', 'tshirt', 't-shirt', 'jeans', 'dress', 'saree', 'kurta', 'jacket',
                 'watch', 'headphone', 'earphone', 'laptop', 'iphone', 'charger', 'mall', 'electronics', 'gadget', 'कपड़े', 'कपडे'],
    'Subscriptions': ['netflix', 'spotify', 'prime', 'hotstar', 'youtube premium', 'icloud', 'google one', 'subscription', 'ott'],
    'Utilities': ['electricity', 'water', 'gas', 'wifi', 'wi-fi', 'internet', 'broadband', 'recharge', 'postpaid', 'dth', 'bijli', 'jio', 'airtel', 'cylinder',
                  'utility', 'utilities', 'बिजली', 'वीज', 'रिचार्ज'],
    'Health': ['doctor', 'hospital', 'medicine', 'pharmacy', 'medical', 'clinic', 'dentist', 'apollo', 'pharmeasy', '1mg', 'lab test', 'blood test', 'gym', 'fitness',
               'workout', 'yoga', 'dawai', 'dawa', 'दवा', 'दवाई', 'औषध', 'औषधे', 'डॉक्टर'],
    'Personal Care': ['haircut', 'salon', 'saloon', 'parlour', 'parlor', 'spa', 'barber', 'facial'],
    'Gifts': ['gift', 'shagun', 'donation'],
    'Education': ['book', 'course', 'udemy', 'coursera', 'school', 'college', 'tuition', 'stationary', 'stationery', 'exam'],
    'Rent': ['rent', 'maintenance'],
    'Salary': ['salary', 'wage', 'paycheck', 'bonus', 'stipend'],
    'Investment': ['stock', 'mutual fund', 'sip', 'gold', 'fd', 'rd', 'crypto'],
}
# Words that say little by themselves: looked at only when nothing above is in the text ("movie ticket" is not a journey).
WEAK_KEYWORDS = {
    'Transport': ['ticket', 'car', 'rental'],
    'Utilities': ['bill', 'phone', 'mobile'],
    'Shopping': ['store', 'shop'],
    'Education': ['fee'],
    'Entertainment': ['game', 'show', 'event'],
    'Rent': ['house'],
}
# Not everyone has these categories: without one, what it used to be called (None: no guess).
NARROW_CATEGORIES = {'Travel': 'Transport', 'Subscriptions': 'Utilities', 'Personal Care': None, 'Gifts': None}

# A keyword counts only as a whole word (a trailing "s"/"es" is fine: "snacks", "taxis"), so "card" is not
# "rd", "teacher" is not "tea", "vegas" is not "gas". \b is not used because Devanagari vowel signs are
# not word characters.
_WORD_CHARS = r'A-Za-z0-9_\u0900-\u097F'


def _patterns(mapping):
    return {
        category: re.compile(
            r'(?<![' + _WORD_CHARS + r'])(?:' + '|'.join(re.escape(k) for k in sorted(keywords, key=len, reverse=True))
            + r')(?:s|es)?(?![' + _WORD_CHARS + r'])',
            re.IGNORECASE,
        )
        for category, keywords in mapping.items()
    }


_KEYWORD_PATTERNS = _patterns(KEYWORD_MAPPING)
_WEAK_PATTERNS = _patterns(WEAK_KEYWORDS)


def _narrow(category, categories):
    """The category itself when the person has one like it, else the broader one."""
    if category not in NARROW_CATEGORIES:
        return category
    if any(category.lower() in (c or '').lower() or (c or '').lower() == category.lower().rstrip('s') for c in categories or []):
        return category
    return NARROW_CATEGORIES[category]


def predict_category_rule_based(description, categories=None):
    """
    Predicts category based on keywords in the description.
    Returns the probable category or None.
    """
    for patterns in (_KEYWORD_PATTERNS, _WEAK_PATTERNS):
        for category, pattern in patterns.items():
            if pattern.search(description):
                return _narrow(category, categories)
    return None

def predict_category_ai(description, user=None, categories=None, history_map=None):
    """
    Predicts category using:
    1. Historical Data (User-specific Custom Categories or pre-fetched history_map)
    2. Rule-Based Keywords (General)
    """
    description = description.strip()
    
    # 0. Check Historical Data (Personalization)
    if history_map is not None:
        desc_lower = description.lower()
        if isinstance(history_map, dict):
            if 'exact' in history_map and desc_lower in history_map['exact']:
                return history_map['exact'][desc_lower]
            elif desc_lower in history_map:
                return history_map[desc_lower]

            words = desc_lower.split()
            if len(words) >= 1:
                first_word = words[0]
                if len(first_word) > 3 and 'prefix' in history_map and first_word in history_map['prefix']:
                    return history_map['prefix'][first_word]
    elif user:
        try:
            # Avoid circular import
            from django.db.models import Count

            from expenses.models import Expense
            
            # 1. Exact match (case insensitive)
            exact_match = Expense.objects.filter(user=user, description__iexact=description).values('category').annotate(count=Count('category')).order_by('-count').first()
            if exact_match:
                return exact_match['category']
                
            # 2. Starts With matches from history
            words = description.split()
            if len(words) >= 1:
                first_word = words[0]
                if len(first_word) > 3:
                     similar = Expense.objects.filter(user=user, description__istartswith=first_word).values('category').annotate(count=Count('category')).order_by('-count').first()
                     if similar:
                          return similar['category']

        except Exception as e:
            logger.debug("Historical category prediction failed: %s", e)
            pass

    # 1. Try Rule-Based First (Fastest, Free)
    category = predict_category_rule_based(description, categories)
    if category:
        # If we have a specific list of user categories, check if the rule-based one matches any
        if categories:
            cat_lower = category.lower()
            cat_words = set(re.findall(r'\w+', cat_lower))
            for uc in categories:
                uc_lower = uc.lower()
                # 1. Exact or substring match
                if uc_lower == cat_lower or uc_lower in cat_lower or cat_lower in uc_lower:
                    return uc
                # 2. Word overlap match (excluding tiny words like 'and', 'the', '&')
                uc_words = set(re.findall(r'\w+', uc_lower))
                significant_overlap = [w for w in cat_words.intersection(uc_words) if len(w) > 2]
                if significant_overlap:
                    return uc
        return category

    return None
