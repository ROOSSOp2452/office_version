import re
from django.core.exceptions import ValidationError


def mobile_number(value):
    value = re.sub(r"[ ()-]", "", value)
    if not re.fullmatch(r"\+?[1-9][0-9]{7,14}", value):
        raise ValidationError("Enter a mobile number with country code (8 to 15 digits).")
    return "+" + value.lstrip("+")


class PasswordComplexity:
    def validate(self, password, user=None):
        if len(password) < 8 or not all(re.search(pattern, password) for pattern in
                                       (r"[A-Z]", r"[a-z]", r"[0-9]", r"[^\w\s]|_")):
            raise ValidationError(self.get_help_text())

    def get_help_text(self):
        return "Use at least 8 characters with uppercase, lowercase, a number and a special character."
