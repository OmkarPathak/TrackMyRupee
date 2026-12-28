"""Guided setup: every word a person reads in a setup is translated, and the labels are written in plain sentence case.

The setups come from the registry, so a setup (or a field) added later is covered without touching this file."""
import re

from django.test import SimpleTestCase
from django.utils import translation

from expenses.flows.registry import FlowRegistry

# Names and acronyms that read the same in every language.
SAME_EVERYWHERE = {
    'SIP', 'RD', 'SIP / RD', 'PPF', 'EPF', 'NPS', 'PPF / EPF / NPS', 'EMI', 'FD', 'SGB',
}
ACRONYMS = {'SIP', 'RD', 'EMI', 'PPF', 'EPF', 'NPS', 'FD', 'SGB', 'RD'}


def _form(flow):
    try:
        return flow.form_class(user=None)
    except TypeError:
        return flow.form_class()


def _strings(flow):
    """Every (where, text) the person reads in this setup, in the active language."""
    out = [('label', flow.label), ('title', flow.title), ('description', flow.description), ('time', flow.estimated_time)]
    out += [('tag', t) for t in flow.tags] + [('creates', c) for c in flow.creates]
    for step in flow.wizard_steps:
        out.append((f'step {step.key} title', step.title))
        if step.help_text:
            out.append((f'step {step.key} help', step.help_text))
    form = _form(flow)
    for name, field in form.fields.items():
        label = field.label if field.label is not None else form[name].label
        out.append((f'field {name} label', label))
        if field.help_text:
            out.append((f'field {name} help', field.help_text))
        if hasattr(field, 'queryset'):
            continue
        for value, text in getattr(field, 'choices', []) or []:
            if value not in ('', None) and isinstance(text, str) or hasattr(text, '_proxy____args'):
                out.append((f'field {name} option {value}', text))
    return [(where, str(text)) for where, text in out if text]


class FlowTranslationTests(SimpleTestCase):
    def english(self, flow):
        with translation.override('en'):
            return dict(_strings(flow))

    def check_language(self, lang):
        missing = []
        for flow in FlowRegistry.all().values():
            english = self.english(flow)
            with translation.override(lang):
                for where, text in _strings(flow):
                    source = english.get(where)
                    if source and text == source and source not in SAME_EVERYWHERE and re.search(r'[A-Za-z]{3,}', source):
                        missing.append(f'{flow.key}: {where}: {source!r}')
        self.assertEqual(missing, [], f'untranslated in {lang}:\n' + '\n'.join(missing))

    def test_every_setup_is_translated_into_hindi(self):
        self.check_language('hi')

    def test_every_setup_is_translated_into_marathi(self):
        self.check_language('mr')

    def test_labels_and_step_names_are_plain_sentence_case(self):
        bad = []
        with translation.override('en'):
            for flow in FlowRegistry.all().values():
                for where, text in _strings(flow):
                    if not (where.endswith('label') and where.startswith('field') or where.endswith('title') and where.startswith('step')):
                        continue
                    words = text.split()
                    shouted = text.isupper() and len(text) > 3
                    title_cased = any(w[:1].isupper() and w.strip('()%,') not in ACRONYMS and w[1:].islower() for w in words[1:])
                    if shouted or title_cased:
                        bad.append(f'{flow.key}: {where}: {text!r}')
        self.assertEqual(bad, [], 'not sentence case:\n' + '\n'.join(bad))

    def test_the_review_page_has_no_all_caps_headings(self):
        from pathlib import Path
        template = Path(__file__).resolve().parents[2] / 'templates/flows/partials/_review.html'
        shouted = re.findall(r'\{% trans "([^"]*)" %\}', template.read_text())
        self.assertEqual([t for t in shouted if len(t) > 3 and t.isupper()], [])
