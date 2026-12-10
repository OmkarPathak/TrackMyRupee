from django.db import migrations

# Search-result snippets for pages that already rank (title and description only: the post itself is not touched).
SNIPPETS = {
    'trackmyrupee-vs-walnut-axio-vs-money-manager': (
        'Walnut (Axio) vs Money Manager vs TrackMyRupee: India 2026',
        'Honest comparison of Walnut (now Axio), Money Manager and TrackMyRupee for India: SMS access, privacy, rupee support, languages and price.',
    ),
    'how-to-track-your-net-worth-in-india': (
        'How to Track Your Net Worth in India (No CA, No Spreadsheet)',
        'Net worth is what you own minus what you owe. How to calculate and track yours in India across FDs, mutual funds, PPF, EPF and loans.',
    ),
}


def add_snippets(apps, schema_editor):
    BlogPost = apps.get_model('blog', 'BlogPost')
    for prefix, (title, description) in SNIPPETS.items():
        for post in BlogPost.objects.filter(slug__startswith=prefix, seo_title='', seo_description=''):
            post.seo_title, post.seo_description = title, description
            post.save(update_fields=['seo_title', 'seo_description'])    # (updated_date is left alone: auto_now only fires on a full save)


class Migration(migrations.Migration):
    dependencies = [('blog', '0004_blogpost_seo_fields')]
    operations = [migrations.RunPython(add_snippets, migrations.RunPython.noop)]
