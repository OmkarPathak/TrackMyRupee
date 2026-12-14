from django import forms
from django.test import SimpleTestCase

from expenses.form_rendering import AppFormRenderer


class Demo(forms.Form):
    required_text = forms.CharField()
    optional_text = forms.CharField(required=False)
    optional_note = forms.CharField(required=False, widget=forms.Textarea)
    optional_number = forms.DecimalField(required=False)
    optional_date = forms.DateField(required=False, widget=forms.DateInput(attrs={'type': 'date'}))
    required_date = forms.DateField(widget=forms.DateInput(attrs={'type': 'date'}))
    optional_choice = forms.ChoiceField(required=False, choices=[('', '---------'), ('a', 'A')])
    optional_all = forms.ChoiceField(required=False, choices=[('', 'Any account'), ('a', 'A')])
    optional_grouped = forms.ChoiceField(required=False, choices=[('G', [('', 'None'), ('a', 'A')])])
    no_empty_choice = forms.ChoiceField(required=False, choices=[('a', 'A'), ('b', 'B')])
    required_choice = forms.ChoiceField(choices=[('', '---------'), ('a', 'A')])
    optional_many = forms.MultipleChoiceField(required=False, choices=[('a', 'A')])
    optional_tick = forms.BooleanField(required=False)
    optional_password = forms.CharField(required=False, widget=forms.PasswordInput)
    optional_file = forms.FileField(required=False)
    optional_hidden = forms.CharField(required=False, widget=forms.HiddenInput)
    opted_out = forms.CharField(required=False, widget=forms.TextInput(attrs={'data-no-clear': ''}))
    read_only = forms.CharField(required=False, widget=forms.TextInput(attrs={'readonly': True}))
    switched_off = forms.CharField(required=False, disabled=True)
    optional_search = forms.CharField(required=False, widget=forms.TextInput(attrs={'type': 'search'}))


class ClearableFieldTests(SimpleTestCase):
    def html(self, name):
        form = Demo()
        form.renderer = AppFormRenderer()
        return str(form[name])

    def test_optional_text_number_date_and_long_text_fields_are_marked(self):
        for name in ('optional_text', 'optional_note', 'optional_number', 'optional_date'):
            self.assertIn('data-clearable', self.html(name), name)

    def test_required_fields_are_not(self):
        for name in ('required_text', 'required_date', 'required_choice'):
            self.assertNotIn('data-clearable', self.html(name), name)

    def test_an_optional_dropdown_with_an_empty_choice_is_marked_and_shows_that_choice_as_its_placeholder(self):
        html = self.html('optional_choice')
        self.assertIn('data-clearable', html)
        self.assertIn('data-placeholder="Select..."', html)           # a row of dashes is no label
        self.assertIn('data-placeholder="Any account"', self.html('optional_all'))
        self.assertIn('data-placeholder="None"', self.html('optional_grouped'))

    def test_a_dropdown_with_no_empty_choice_cannot_be_cleared(self):
        self.assertNotIn('data-clearable', self.html('no_empty_choice'))

    def test_widgets_where_an_empty_value_means_something_else_are_left_alone(self):
        for name in ('optional_many', 'optional_tick', 'optional_password', 'optional_file', 'optional_hidden',
                     'optional_search', 'switched_off', 'read_only', 'opted_out'):
            self.assertNotIn('data-clearable', self.html(name), name)
