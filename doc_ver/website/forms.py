import re

from django import forms

from .models import ContactInquiry


class ContactForm(forms.ModelForm):
    website = forms.CharField(required=False, widget=forms.HiddenInput)

    class Meta:
        model = ContactInquiry
        fields = ("full_name", "email", "mobile_number", "subject", "inquiry_type", "message")
        labels = {"mobile_number": "Mobile number (optional)"}
        widgets = {
            "full_name": forms.TextInput(attrs={"autocomplete": "name"}),
            "email": forms.EmailInput(attrs={"autocomplete": "email"}),
            "mobile_number": forms.TextInput(attrs={"type": "tel", "autocomplete": "tel"}),
            "message": forms.Textarea(attrs={"rows": 6}),
        }

    def clean_mobile_number(self):
        value = self.cleaned_data["mobile_number"]
        if value and (not re.fullmatch(r"\+?[\d ().-]+", value)
                      or not 7 <= sum(c.isdigit() for c in value) <= 15):
            raise forms.ValidationError("Enter a phone number with 7 to 15 digits.")
        return value
