"""Sign-in and sign-up forms keyed on the e-mail address."""

from django import forms
from django.contrib.auth import get_user_model
from django.contrib.auth.forms import AuthenticationForm, UserCreationForm

from .backends import email_is_taken


def unique_username(email):
    """A free ``auth.User`` username derived from *email*'s local part.

    ``auth.User`` still requires a unique username, but nobody ever types it, so
    it is made up from the address and de-duplicated with a numeric suffix.
    """
    User = get_user_model()
    base = "".join(c for c in email.split("@")[0] if c.isalnum() or c in "._-")[:140] or "user"
    candidate, n = base, 1
    while User._default_manager.filter(username=candidate).exists():
        n += 1
        candidate = f"{base}{n}"
    return candidate


class EmailAuthenticationForm(AuthenticationForm):
    """Django's login form with the username field relabelled as an e-mail.

    The field is still *named* ``username`` — that is the name ``AuthenticationForm``
    and ``authenticate()`` speak — but it accepts and validates an e-mail address,
    which ``accounts.backends.EmailBackend`` then resolves to a user.
    """

    username = forms.EmailField(
        label="E-mail",
        widget=forms.EmailInput(
            attrs={"autofocus": True, "autocomplete": "email", "placeholder": "vas@email.cz"}
        ),
    )
    password = forms.CharField(
        label="Heslo",
        strip=False,
        widget=forms.PasswordInput(
            attrs={"autocomplete": "current-password", "placeholder": "••••••••"}
        ),
    )

    error_messages = {
        **AuthenticationForm.error_messages,
        "invalid_login": "Nesprávný e-mail nebo heslo.",
        "inactive": "Tento účet je deaktivovaný.",
    }


class EmailSignupForm(UserCreationForm):
    """Create an account from an e-mail + password; no username is asked for.

    The username ``auth.User`` requires comes from :func:`unique_username`. The
    user never sees it — every later login goes through the e-mail.
    """

    email = forms.EmailField(
        label="E-mail",
        widget=forms.EmailInput(
            attrs={"autofocus": True, "autocomplete": "email", "placeholder": "vas@email.cz"}
        ),
    )
    first_name = forms.CharField(
        label="Jméno",
        required=False,
        widget=forms.TextInput(attrs={"autocomplete": "given-name", "placeholder": "nepovinné"}),
    )

    class Meta:
        model = get_user_model()
        fields = ["email", "first_name"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["password1"].label = "Heslo"
        self.fields["password2"].label = "Heslo znovu"
        for name in ("password1", "password2"):
            self.fields[name].widget.attrs.update(
                {"autocomplete": "new-password", "placeholder": "••••••••"}
            )

    def clean_email(self):
        email = self.cleaned_data["email"].strip()
        if email_is_taken(email):
            raise forms.ValidationError("Účet s tímto e-mailem už existuje.")
        return email

    def save(self, commit=True):
        user = super().save(commit=False)
        user.email = self.cleaned_data["email"]
        user.username = unique_username(user.email)
        if commit:
            user.save()
        return user
