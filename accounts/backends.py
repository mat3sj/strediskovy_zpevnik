"""Sign in with an e-mail address instead of a username.

The project keeps Django's stock ``auth.User`` model (swapping ``AUTH_USER_MODEL``
on a live database is disruptive and buys nothing here) and moves the e-mail login
into an authentication backend instead. ``User.email`` carries no database-level
uniqueness, so the lookup deliberately refuses to guess when two accounts share an
address — see :func:`email_is_taken`, which the sign-up form uses to stop that
situation arising in the first place.
"""

from django.contrib.auth import get_user_model
from django.contrib.auth.backends import ModelBackend


def email_is_taken(email, *, exclude_pk=None):
    """Is *email* already used by an account (case-insensitively)?"""
    users = get_user_model()._default_manager.filter(email__iexact=(email or "").strip())
    if exclude_pk is not None:
        users = users.exclude(pk=exclude_pk)
    return users.exists()


class EmailBackend(ModelBackend):
    """Authenticate ``username=<e-mail>`` against ``User.email``.

    Django's login machinery always passes the credential as ``username``; this
    backend simply resolves it through the e-mail column. It is listed *before*
    ``ModelBackend`` so e-mail wins, while a real username still authenticates via
    the fallback — which keeps ``createsuperuser`` accounts usable.
    """

    def authenticate(self, request, username=None, password=None, **kwargs):
        User = get_user_model()
        email = (username or kwargs.get("email") or "").strip()
        if not email or password is None:
            return None

        matches = list(User._default_manager.filter(email__iexact=email)[:2])
        if len(matches) != 1:
            # No account, or an ambiguous duplicate address. Still run the hasher
            # once so a missing account takes as long as a wrong password does.
            User().set_password(password)
            return None

        user = matches[0]
        if user.check_password(password) and self.user_can_authenticate(user):
            return user
        return None
