"""Cents in lists, one of something, the payment methods an edit allows, long import previews and "Add again" in the sheets."""
import re
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

from django.conf import settings
from django.contrib.auth.models import User
from django.template import Context, Template
from django.test import SimpleTestCase, TestCase
from django.urls import reverse
from django.utils import timezone, translation

from expenses.forms import ExpenseForm
from expenses.importing.service import DUPLICATE, NEW, POSSIBLE
from expenses.models import Account, Expense, Income, Transfer
from expenses.templatetags.digit_filters import compact_amount, entry_amount, exact_amount, ind_comma
from expenses.views.imports import MAX_PREVIEW_ROWS, _rows_to_list

D = Decimal


class Amounts(SimpleTestCase):
    def test_one_entry_keeps_its_cents(self):
        for value, currency, text in ((D('12.50'), '$', '12.50'), (D('1234.5'), '$', '1,234.50'), (D('450.00'), '₹', '450'),
                                      (D('99999.99'), '₹', '99,999.99'), (D('-12.5'), '₹', '-12.50'), (None, '₹', None)):
            self.assertEqual(exact_amount(value, currency) if value is not None else None, text)
            if value is not None:
                self.assertEqual(entry_amount(value, currency), text)
        self.assertIn('data-exact="$1,250,000.50"', entry_amount(D('1250000.50'), '$'))

    def test_a_half_rounds_up(self):
        self.assertEqual([ind_comma(v, '$') for v in (12.5, 13.5, -12.5, 0.5, -0.2)], ['13', '14', '-13', '1', '0'])
        self.assertEqual([ind_comma(v, '₹') for v in (12.5, 123456.5, -0.2)], ['13', '1,23,457', '0'])
        self.assertEqual([compact_amount(v, '$') for v in (12.5, -0.4)], ['13', '0'])


class Base(TestCase):
    def setUp(self):
        self.user = User.objects.create_user('fixes', password='pw')
        profile = self.user.profile
        profile.tier, profile.has_seen_tutorial, profile.currency, profile.has_completed_onboarding = 'PRO', True, '$', True
        profile.save()
        self.client.force_login(self.user)
        self.bank = self.account('Checking', 'SAVINGS_ACCOUNT')
        self.card = self.account('Visa', 'CREDIT_CARD')
        self.cash = self.account('Wallet', 'CASH_WALLET')

    def account(self, name, kind):
        return Account.objects.create(user=self.user, name=name, account_type=kind, balance=D('5000'), currency='$')

    def expense(self, **kw):
        kw = {'amount': D('12.50'), 'currency': '$', 'account': self.bank, 'description': 'Coffee', 'category': 'Food',
              'payment_method': 'Debit Card', 'date': timezone.localdate(), **kw}
        return Expense.objects.create(user=self.user, **kw)


class Lists(Base):
    def test_every_list_shows_the_cents_of_an_entry(self):
        self.expense()
        Income.objects.create(user=self.user, amount=D('20.75'), currency='$', account=self.bank, source_type='Salary', date=timezone.localdate())
        Transfer.objects.create(user=self.user, from_account=self.bank, to_account=self.cash, amount=D('5.25'), date=timezone.localdate())
        every = self.client.get(reverse('all-transactions')).content.decode()
        for text in ('12.50', '20.75', '5.25'):
            self.assertIn(text, every)
        for name, text in (('expense-list', '12.50'), ('income-list', '20.75'), ('transfer-list', '5.25')):
            self.assertIn(text, self.client.get(reverse(name)).content.decode(), name)

    def test_the_expense_total_is_in_the_persons_own_currency(self):
        self.expense()
        self.assertNotIn('₹', re.sub(r'<script.*?</script>|<select.*?</select>', '', self.client.get(reverse('expense-list')).content.decode(), flags=re.S)
                         .split('id="filtered', 1)[0].split('page-sub', 1)[1][:900])

    def test_one_of_something_is_not_plural(self):
        self.expense()
        page = re.sub(r'<[^>]+>|\s+', ' ', self.client.get(reverse('all-transactions')).content.decode())
        self.assertRegex(re.sub(r'\s+', ' ', page), r'\b1 transaction\b')
        self.assertNotRegex(re.sub(r'\s+', ' ', page), r'\b1 (transactions|expenses)\b')

    def test_one_deleted_expense_is_said_so(self):
        e = self.expense()
        reply = self.client.post(reverse('expense-bulk-delete'), {'expense_ids': [e.pk]}, follow=True)
        self.assertContains(reply, '1 expense deleted successfully.')


class EditedPaymentMethod(Base):
    def form(self, expense, **changes):
        data = {'date': expense.date, 'amount': expense.amount, 'currency': '$', 'account': expense.account_id, 'description': expense.description,
                'category': expense.category, 'payment_method': expense.payment_method, **changes}
        return ExpenseForm(data, instance=expense, user=self.user)

    def setUp(self):
        super().setUp()
        from expenses.models import Category
        Category.objects.get_or_create(user=self.user, name='Food')

    def test_a_pair_that_cannot_be_is_refused(self):
        for changes in ({'account': self.card.pk}, {'account': self.cash.pk}, {'payment_method': 'Credit Card'}):
            form = self.form(self.expense(), **changes)
            self.assertFalse(form.is_valid(), changes)
            self.assertEqual(list(form.errors), ['payment_method'])
        self.assertEqual(form.errors['payment_method'], ['Credit Card does not go with Checking. Choose another payment method or account.'])

    def test_a_pair_that_can_be_is_saved(self):
        for changes in ({'account': self.card.pk, 'payment_method': 'UPI'}, {'account': self.cash.pk, 'payment_method': 'Cash'}, {'payment_method': 'Cash'}):
            self.assertTrue(self.form(self.expense(), **changes).is_valid(), changes)

    def test_an_old_mismatch_does_not_stop_other_changes(self):
        odd = self.expense(account=self.cash, payment_method='Credit Card')
        self.assertTrue(self.form(odd, description='Tea').is_valid())
        self.assertFalse(self.form(odd, payment_method='UPI').is_valid())


class LongImportPreview(SimpleTestCase):
    def test_rows_that_need_a_look_are_always_listed(self):
        rows = [SimpleNamespace(n=i, status=NEW) for i in range(1600)]
        for i in (1200, 1599):
            rows[i].status = POSSIBLE
        rows[3].status = DUPLICATE
        shown = _rows_to_list(rows)
        self.assertEqual(len(shown), MAX_PREVIEW_ROWS)
        self.assertEqual([r.n for r in shown[-3:]], [997, 1200, 1599])
        self.assertEqual([r.n for r in shown], sorted(r.n for r in shown))
        self.assertEqual(_rows_to_list(rows[:5]), rows[:5])


class AddAgain(Base):
    def again(self, url, pk):
        return self.client.get(url, {'again': pk}).json()['data'].get('again')

    def test_the_sheets_get_the_details_of_the_entry(self):
        e = self.expense(description='Netflix (Recurring)')
        past = self.again(reverse('expense-composer-data'), e.uuid)
        self.assertEqual((past['amount'], past['description'], past['account_id'], past['payment_method']), ('12.50', 'Netflix', self.bank.pk, 'Debit Card'))
        i = Income.objects.create(user=self.user, amount=D('900'), currency='$', account=self.bank, source_type='Salary', description='May', date=timezone.localdate())
        self.assertEqual(self.again(reverse('money-sheet-data', args=['income']), i.uuid),
                         {'amount': '900', 'description': 'May', 'source': 'Salary', 'currency': '$', 'account_id': self.bank.pk})
        t = Transfer.objects.create(user=self.user, from_account=self.bank, to_account=self.cash, amount=D('40'), description='ATM', date=timezone.localdate())
        self.assertEqual(self.again(reverse('money-sheet-data', args=['move']), t.uuid),
                         {'amount': '40', 'description': 'ATM', 'from': self.bank.pk, 'to': self.cash.pk})

    def test_someone_elses_entry_or_a_wrong_id_gives_nothing(self):
        other = User.objects.create_user('other', password='pw')
        theirs = Expense.objects.create(user=other, amount=D('5'), currency='$', description='Secret', category='Food', date=timezone.localdate())
        for pk in (theirs.uuid, 'nonsense'):
            self.assertIsNone(self.again(reverse('expense-composer-data'), pk))
            self.assertIsNone(self.again(reverse('money-sheet-data', args=['income']), pk))

    def test_the_row_opens_the_sheet(self):
        e = self.expense()
        html = self.client.get(reverse('all-transactions')).content.decode()
        self.assertRegex(html, r'data-day-drawer="add"[^>]*data-again="%s"[^>]*href="[^"]*\?again=%s' % ((f'(?:{e.uuid}|{e.uuid.hex})',) * 2))


class Words(SimpleTestCase):
    def test_the_counted_messages_have_both_forms_in_every_language(self):
        source = "{% load i18n %}{% blocktrans count n=n %}{{ n }} day{% plural %}{{ n }} days{% endblocktrans %}"
        self.assertEqual([Template(source).render(Context({'n': n})) for n in (1, 2)], ['1 day', '2 days'])
        for language, one, many in (('hi', '1 महीना पहले!', '2 महीने पहले!'), ('mr', '1 महिना आधी!', '2 महिने आधी!')):
            with translation.override(language):
                self.assertEqual([translation.ngettext('%(months)d month early!', '%(months)d months early!', n) % {'months': n} for n in (1, 2)], [one, many])

    def test_the_guides_links_inside_a_page_lead_somewhere(self):
        guide = Path(settings.BASE_DIR) / 'guide-src'

        def ids(page):
            text = page.read_text(encoding='utf-8')
            return set(re.findall(r'\{ ?#([\w-]+)', text)) | {re.sub(r'[\s]+', '-', re.sub(r'[^\w\s-]', '', h.lower()).strip()) for h in re.findall(r'^#+ (.+)$', text, re.M)}
        lost = []
        for page in guide.rglob('*.md'):
            for path, anchor in re.findall(r'\]\(([^)#\s]*)#([\w-]+)\)', page.read_text(encoding='utf-8')):
                target = (page.parent / path).resolve() if path else page
                if '://' not in path and target.exists() and anchor.isascii() and anchor not in ids(target):
                    lost.append(f'{page.relative_to(guide)} -> {path}#{anchor}')
        self.assertEqual("\n".join(lost), "")
