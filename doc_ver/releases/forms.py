from django import forms
from .models import ApplicationRelease


class ReleaseForm(forms.ModelForm):
    class Meta:
        model = ApplicationRelease
        fields = ["version", "title", "notes", "channel", "mandatory_update"]

    def clean(self):
        data = super().clean()
        if data.get("channel") == "stable" and "-" in data.get("version", ""):
            raise forms.ValidationError("Prerelease versions must use the alpha or beta channel.")
        return data
