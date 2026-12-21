from .models import Organization
import re
from django import forms
from django.contrib.auth.forms import UserCreationForm
from django.core.exceptions import ValidationError

from .models import Account, Collaborator
from .validation import mobile_number


class Contacts(forms.ModelForm):
    mobile = forms.CharField(max_length=32, widget=forms.TextInput(attrs={"type": "tel", "pattern": r"[\+0-9 \(\)\-]{8,32}"}))
    class Meta:
        model = Account
        fields = ("email", "mobile")

    def clean_email(self):
        email = self.cleaned_data["email"].lower()
        if Account.objects.filter(email__iexact=email).exclude(pk=self.instance.pk).exists():
            raise ValidationError("This email address is already registered.")
        return email

    def clean_mobile(self):
        return mobile_number(self.cleaned_data["mobile"])


class Register(Contacts, UserCreationForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["username"].help_text = "Use letters, numbers, dots, underscores, hyphens or plus signs."
        self.fields["mobile"].label = "Mobile number"
        self.fields["mobile"].help_text = "Include your country code."
        self.fields["password1"].help_text = "Use 8 or more characters with uppercase, lowercase, a number and a symbol. Avoid common passwords and personal details."
        self.fields["password2"].label = "Confirm password"
        self.fields["password2"].help_text = ""

    class Meta(Contacts.Meta):
        fields = ("username", "email", "mobile")

    def clean_username(self):
        name = self.cleaned_data["username"]
        if "@" in name or re.fullmatch(r"[+0-9()-]+", name):
            raise ValidationError("Choose a username distinct from an email or mobile number.")
        if Account.objects.filter(username__iexact=name).exists() or Organization.objects.filter(slug__iexact=name).exists():
            raise ValidationError("This username is already registered.")
        return name


class Profile(forms.ModelForm):
    class Meta:
        model = Account
        fields = ("username", "bio", "timezone")
        widgets = {"bio": forms.Textarea(attrs={"rows": 3, "maxlength": 1000})}

    def clean_username(self):
        name = self.cleaned_data["username"]
        if Organization.objects.filter(slug__iexact=name).exists() or "@" in name or re.fullmatch(r"[+0-9()-]+", name) or Account.objects.filter(
                username__iexact=name).exclude(pk=self.instance.pk).exists():
            raise ValidationError("Choose a unique username distinct from an email or number.")
        return name

    def clean_bio(self):
        value = self.cleaned_data["bio"]
        if len(value) > 1000:
            raise ValidationError("Use at most 1000 characters.")
        return value

    def clean_timezone(self):
        from zoneinfo import available_timezones
        value = self.cleaned_data["timezone"]
        if value not in available_timezones():
            raise ValidationError("Enter an IANA timezone such as Asia/Kolkata.")
        return value


class Login(forms.Form):
    identifier = forms.CharField(label="Username, email or mobile number", max_length=254,
                                 widget=forms.TextInput(attrs={"autocomplete": "username", "autocapitalize": "none"}))
    password = forms.CharField(widget=forms.PasswordInput(attrs={"autocomplete": "current-password"}), strip=False)


class RepositoryForm(forms.Form):
    organization = forms.ModelChoiceField(queryset=Organization.objects.none(), required=False, empty_label="Personal account", label="Repository owner")
    visibility = forms.ChoiceField(choices=[("", "Use public checkbox"), ("private", "Private"), ("public", "Public"), ("internal", "Internal (organization only)")], required=False)

    def __init__(self, *args, account=None, **kwargs):
        super().__init__(*args, **kwargs)
        if account:
            from .permissions import can_create
            self.fields["organization"].queryset = Organization.objects.filter(pk__in=[o.pk for o in Organization.objects.filter(memberships__account=account) if can_create(account, o)])

    name = forms.CharField(max_length=100)
    def clean_name(self):
        from folio.repository_urls import component
        try:
            return component(self.cleaned_data['name'])
        except ValueError as error:
            raise forms.ValidationError(str(error)) from None
    description = forms.CharField(max_length=2000, required=False, widget=forms.Textarea(attrs={"rows": 3}))
    public = forms.BooleanField(required=False, label="Public repository")


class MemberForm(forms.Form):
    username = forms.CharField(max_length=150)
    role = forms.ChoiceField(choices=(*Collaborator.Role.choices, ("remove", "Remove access")))


class ConfirmPassword(forms.Form):
    password = forms.CharField(widget=forms.PasswordInput, strip=False)


class ContactForm(ConfirmPassword):
    field = forms.ChoiceField(choices=[("email", "Email address"), ("mobile", "Mobile number")])
    target = forms.CharField(label="New address or number", max_length=254)

    def clean(self):
        data = super().clean()
        if "field" in data and "target" in data:
            target = (forms.EmailField().clean(data["target"]).lower() if data["field"] == "email"
                      else mobile_number(data["target"]))
            if Account.objects.filter(**{data["field"]: target}).exists():
                raise ValidationError("This contact is already registered.")
            data["target"] = target
        return data
