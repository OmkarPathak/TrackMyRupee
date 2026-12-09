import bleach
import markdown as md
from django import template
from django.template.defaultfilters import stringfilter
from django.utils.safestring import mark_safe

register = template.Library()

@register.filter()
@stringfilter
def markdown(value):
    html_content = md.markdown(value, extensions=['markdown.extensions.fenced_code'])
    
    # Define allowed tags and attributes
    allowed_tags = [
        'h1', 'h2', 'h3', 'h4', 'h5', 'h6', 
        'p', 'b', 'i', 'strong', 'em', 'code', 'pre', 
        'ul', 'ol', 'li', 'a', 'img', 'blockquote', 'br', 'hr',
        'table', 'thead', 'tbody', 'tr', 'th', 'td'
    ]
    
    allowed_attributes = {
        'a': ['href', 'title', 'target'],
        'img': ['src', 'alt', 'title'],
        '*': ['class'] # Allow classes for styling
    }
    
    cleaned_content = bleach.clean(
        html_content, 
        tags=allowed_tags, 
        attributes=allowed_attributes,
        strip=True
    )
    
    return mark_safe(cleaned_content)


@register.filter()
@stringfilter
def plain_text(value, limit=158):
    """Text for a meta description: markdown marks (*emphasis*, `code`, links) taken out, white space tidied, and cut at a
    word before ``limit`` characters with an ellipsis."""
    import re
    text = re.sub(r'!?\[([^\]]*)\]\([^)]*\)', r'\1', value)          # [label](url) -> label
    text = re.sub(r'[*_`#>]+', '', text)
    text = ' '.join(text.split())
    limit = int(limit)
    if len(text) <= limit:
        return text
    return text[:limit - 1].rsplit(' ', 1)[0].rstrip(' ,;:.') + '\u2026'
