"""Public explainer pages written around what people search for (is Axio safe, Axio vs Walnut, net worth tracker for India).

Each page is a title, an opening, sections and questions; one template draws them all. Statements about other products
are limited to what their own listings say, and say so (see TODO-VERIFY)."""
import json

from django.shortcuts import redirect
from django.urls import reverse
from django.utils.translation import gettext_lazy as _
from django.views.generic import TemplateView

__all__ = ['GuidePageView']

# TODO-VERIFY: what the pages say about Axio and Walnut comes from the app's own store listings (Dec 2026). Check the
# listings again before changing the wording, and do not turn anything here into a claim the listings do not make.
GUIDE_PAGES = {
    'is-axio-safe': {
        'section': 'alternatives',
        'meta_title': _('Is Axio Safe? What the App Reads and How to Check'),
        'meta_description': _("Is Axio (formerly Walnut) safe to use? What it asks for, what its listing says it does with your SMS, and a checklist to judge any money app."),
        'h1': _('Is Axio safe to use?'),
        'lead': _("Axio is the money-manager app that used to be called Walnut. Whether it is safe for you depends on what you are comfortable sharing, so here is what it asks for and how to check any app like it."),
        'sections': [
            {
                'heading': _('What Axio is'),
                'paragraphs': [
                    _("Axio is an expense tracker and budgeting app for India. It was launched as Walnut and was renamed Axio; its store listing now shows the company as Axio Digital, and the app also offers credit through a partner lender."),
                    _("Its main way of working is reading bank and card messages on your phone, so your spends are logged without you typing them."),
                ],
            },
            {
                'heading': _('What it asks for, and what it says about it'),
                'paragraphs': [
                    _("An app that logs spends from messages needs permission to read your SMS. Axio's listing says it does not read your personal messages or upload sensitive data; it reads the transaction messages from banks."),
                    _("We have not audited Axio, so we cannot confirm that. What you can do is look at the permissions it requests on your own phone and decide if you are comfortable with them."),
                ],
            },
            {
                'heading': _('How to judge any money app'),
                'bullets': [
                    _("Permissions: does it want SMS, contacts, email or your bank login? Each is a trade of convenience for access."),
                    _("What leaves your phone: is your data stored on the phone or on the company's servers, and for what?"),
                    _("Who runs it: is there a registered company, a privacy policy and a way to contact them?"),
                    _("Your exit: can you export your data and delete your account?"),
                    _("How it earns: from a subscription, or from loans, cards and ads offered to you?"),
                ],
            },
            {
                'heading': _('If you would rather not give SMS access'),
                'paragraphs': [
                    _("TrackMyRupee takes the other route. It never asks for SMS, email or bank-login access: you type a spend the way you would write a message (for example \"swiggy 320\"), and recurring bills are added by themselves. It is open source, so the code can be read."),
                ],
            },
        ],
        'faqs': [
            {'question': _('Is Axio the same as Walnut?'),
             'answer': _('Yes. Walnut was renamed Axio. See Axio vs Walnut for what that means if you are comparing them.')},
            {'question': _('Does Axio read all my SMS?'),
             'answer': _("Its listing says it does not read personal messages and reads only transaction messages. Check the permission it requests on your phone, and read its privacy policy, to decide for yourself.")},
            {'question': _('Is there an expense tracker for India that needs no SMS permission?'),
             'answer': _('Yes. TrackMyRupee needs no SMS, email or bank-login access. You log spends by typing them, and it also tracks budgets and net worth.')},
        ],
        'links': [('axio-alternative', _('Axio alternative without SMS access')), ('axio-vs-walnut', _('Axio vs Walnut')),
                  ('alternatives', _('How to choose a finance app in India'))],
    },
    'axio-vs-walnut': {
        'section': 'alternatives',
        'meta_title': _('Axio vs Walnut: Same App, New Name'),
        'meta_description': _("Axio vs Walnut: Walnut was renamed Axio, so they are one app. What changed, what stayed, and what to compare if you are choosing an expense tracker."),
        'h1': _('Axio vs Walnut: they are the same app'),
        'lead': _("If you are comparing Axio with Walnut, there is nothing to choose between: Walnut is now called Axio. Here is what that means, and what is worth comparing instead."),
        'sections': [
            {
                'heading': _('What happened'),
                'paragraphs': [
                    _("Walnut, the money-manager app, was renamed Axio. The release notes of the app say Walnut and its lending side were brought together under the one Axio name, and its store listing now shows Axio as the company."),
                    _("Reviews, blog posts and videos that say Walnut are about the same app that is now Axio."),
                ],
            },
            {
                'heading': _('So what should you compare?'),
                'paragraphs': [
                    _("The real choice is between kinds of tracker, not names. Axio, like Walnut before it, works from your bank messages. The questions that matter are the same for any app:"),
                ],
                'bullets': [
                    _("Do you want spends logged for you from SMS, or are you happy to log them yourself?"),
                    _("Do you want only daily spending, or net worth too: mutual funds, FDs, PPF, EPF, NPS and loans?"),
                    _("Does the app earn from a subscription or from loan and card offers?"),
                    _("Can you export your data and leave?"),
                ],
            },
            {
                'heading': _('Where TrackMyRupee fits'),
                'paragraphs': [
                    _("TrackMyRupee is a manual tracker: no SMS, email or bank-login access. You type a spend in a few seconds, budgets follow your salary cycle, and net worth covers accounts, mutual fund holdings, FDs and loans. It has a free plan that does not expire."),
                ],
            },
        ],
        'faqs': [
            {'question': _('Is Walnut still available?'),
             'answer': _('The Walnut app continues under the Axio name. Check the app store listing for the current name and version.')},
            {'question': _('Is Axio better than Walnut?'),
             'answer': _('They are one app, so there is nothing to compare. If you are choosing between expense trackers, compare how each one gets your data in and what it earns from.')},
        ],
        'links': [('is-axio-safe', _('Is Axio safe?')), ('walnut-alternative-no-sms', _('Walnut alternative without SMS access')),
                  ('axio-alternative', _('Axio alternative'))],
    },
    'net-worth-tracker-india': {
        'section': 'product',
        'meta_title': _('Net Worth Tracker for India: No Bank Login, Free Plan'),
        'meta_description': _("Track your net worth in India across bank accounts, mutual funds, stocks, FDs, PPF, EPF, NPS and loans, without linking your bank or email. Free plan."),
        'h1': _('A net worth tracker for India that needs no bank login'),
        'lead': _("Your net worth is everything you own minus everything you owe. TrackMyRupee shows it in one number, with the trend, without asking for your bank login, SMS or email."),
        'sections': [
            {
                'heading': _('What it adds up'),
                'bullets': [
                    _("Bank accounts, cash and wallets"),
                    _("Mutual fund holdings and SIPs, and stocks"),
                    _("Fixed deposits, PPF, EPF and NPS"),
                    _("Loans and credit cards, taken off as what you owe (loans are on the paid plans)"),
                ],
            },
            {
                'heading': _('How it works'),
                'paragraphs': [
                    _("You add each account or holding once and update its balance when you like, for example once a month. Spends and income you log move the account balances for you, and loans reduce as you record EMIs. The net worth number and its history follow."),
                    _("Nothing is pulled from your bank or inbox, so you decide what is in it."),
                ],
            },
            {
                'heading': _('Manual or automatic?'),
                'paragraphs': [
                    _("Apps that link accounts fill in balances by themselves, but they need access to your email or financial credentials. A manual tracker takes a few minutes a month and keeps that access with you. If you want the trade-offs in detail, read the guide below."),
                ],
            },
        ],
        'faqs': [
            {'question': _('Is there a free net worth tracker in India?'),
             'answer': _('Yes. TrackMyRupee has a free plan that does not expire, and net worth is on every plan. The free plan keeps a shorter history, and tracking loans is on the paid plans; see the pricing page.')},
            {'question': _('Do I have to link my bank or Gmail?'),
             'answer': _('No. It never asks for bank login, SMS or email access. You enter balances yourself.')},
            {'question': _('Can I track a loan as a liability?'),
             'answer': _('Yes, on the paid plans. Add the loan and record the EMIs; what you still owe is taken off your net worth, with the schedule to the end of the loan.')},
        ],
        'blog_prefix': 'how-to-track-your-net-worth-in-india',
        'links': [('family-net-worth-tracker', _('Net worth for the whole family')), ('indmoney-alternative-privacy', _('INDmoney alternative')),
                  ('alternatives', _('How to choose a finance app in India'))],
    },
    'family-net-worth-tracker': {
        'section': 'product',
        'meta_title': _('Family Net Worth Tracker for India: Share Only What You Choose'),
        'meta_description': _("Track your family's net worth in India. Up to five people each keep their own account and share only chosen accounts, never transactions."),
        'h1': _('A family net worth tracker where everyone keeps their own account'),
        'lead': _("Most couples and families hold money in several places and know the total only roughly. With family sharing, each person keeps a separate account and shares only what they choose."),
        'sections': [
            {
                'heading': _('What the family sees'),
                'bullets': [
                    _("A combined net worth of the accounts people have chosen to share"),
                    _("Who holds which account, card, policy or loan"),
                    _("A preview of exactly what each person is showing, before anything is shared"),
                    _("Optionally, an emergency sheet and gentle notes for each other"),
                ],
            },
            {
                'heading': _('What stays private'),
                'paragraphs': [
                    _("Only accounts are shared, never transactions. Each person logs their own spends in their own account."),
                ],
            },
            {
                'heading': _('Who it is for'),
                'paragraphs': [
                    _("Up to five people can be in one family, for example a couple and parents. Every member needs the Pro plan; see the pricing page."),
                ],
            },
        ],
        'faqs': [
            {'question': _('Can my spouse see my spending?'),
             'answer': _('No. Only the accounts you choose to share are visible, and transactions are never shared.')},
            {'question': _('How many people can join?'),
             'answer': _('Up to five people, each with their own account.')},
            {'question': _('Do all members need a paid plan?'),
             'answer': _('Yes, family sharing needs Pro for every member.')},
        ],
        'blog_prefix': 'how-to-track-your-net-worth-in-india',
        'links': [('net-worth-tracker-india', _('Net worth tracker for India')), ('pricing', _('Plans and pricing'))],
    },
}


class GuidePageView(TemplateView):
    template_name = 'guide_page.html'
    page = None

    def dispatch(self, request, *args, **kwargs):
        if request.user.is_authenticated:
            return redirect('home')
        return super().dispatch(request, *args, **kwargs)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        data = GUIDE_PAGES[self.page]
        context.update(data)
        context['links'] = [(reverse(name), label) for name, label in data['links']]
        if data.get('blog_prefix'):
            from blog.models import BlogPost
            post = BlogPost.objects.filter(slug__startswith=data['blog_prefix']).first()
            context['guide_post'] = post
        context['faq_schema'] = json.dumps({
            '@context': 'https://schema.org',
            '@type': 'FAQPage',
            'mainEntity': [
                {'@type': 'Question', 'name': str(faq['question']),
                 'acceptedAnswer': {'@type': 'Answer', 'text': str(faq['answer'])}}
                for faq in data['faqs']
            ],
        }, ensure_ascii=False).replace('</', '<\\/')
        return context
