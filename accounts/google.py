"""Sign in with Google: OpenID Connect, authorization-code flow.

A page of code rather than a dependency. The songbook needs one provider and one
flow, and django-allauth would bring a second account system (its own sign-in and
sign-up pages, models and middleware) to sit beside the e-mail login in this app.

What each piece of the round trip is for:

- ``state`` ties Google's redirect back to the browser session that started it,
  so nobody can sign a victim into the attacker's account (login CSRF).
- PKCE (``code_verifier`` / ``code_challenge``) makes an intercepted
  authorization code useless to anyone but this server.
- ``nonce`` binds the ID token to this one attempt.

The ID token comes straight from Google's token endpoint, over TLS, in exchange
for the client secret, so its signature does not need checking: Google documents
exactly this case as safe ("Obtain user information from the ID token",
developers.google.com/identity/openid-connect/openid-connect). Its claims are
still checked, and only an address Google itself has verified is accepted.

The e-mail address is what links a Google sign-in to an account, the same as the
password login: an existing account with that address is signed in, a new address
gets a new account, just as the sign-up form would make it.
"""

import base64
import hashlib
import json
import secrets
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from django.conf import settings
from django.contrib.auth import get_user_model
from django.urls import reverse
from django.utils.crypto import constant_time_compare
from django.utils.http import url_has_allowed_host_and_scheme

from .forms import unique_username

AUTHORIZE_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
ISSUERS = ("https://accounts.google.com", "accounts.google.com")

# The attempt in progress, kept server-side in the session between the redirect
# to Google and the redirect back. Popped on return, so it works exactly once.
SESSION_KEY = "google_sign_in"

GENERIC_FAILURE = "Přihlášení přes Google se nepovedlo. Zkuste to prosím znovu."


class GoogleSignInError(Exception):
    """Stops a Google sign-in. ``str()`` is for the log, ``user_message`` for the page."""

    def __init__(self, reason, user_message=GENERIC_FAILURE):
        super().__init__(reason)
        self.user_message = user_message


def is_enabled():
    """Both credentials are configured (settings refuse to start with only one)."""
    return bool(settings.GOOGLE_CLIENT_ID and settings.GOOGLE_CLIENT_SECRET)


def callback_url(request):
    """The redirect URI, which must match the OAuth client in Google Cloud exactly."""
    return request.build_absolute_uri(reverse("accounts:google_callback"))


def _code_challenge(verifier):
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


def start(request, next_url=""):
    """Record a new attempt in the session and return Google's consent-screen URL."""
    if not url_has_allowed_host_and_scheme(
        next_url, allowed_hosts={request.get_host()}, require_https=request.is_secure()
    ):
        next_url = ""
    attempt = {
        "state": secrets.token_urlsafe(32),
        # 86 characters of [A-Za-z0-9_-], inside PKCE's 43-128 and its alphabet.
        "verifier": secrets.token_urlsafe(64),
        "nonce": secrets.token_urlsafe(32),
        "next": next_url,
    }
    request.session[SESSION_KEY] = attempt
    params = {
        "client_id": settings.GOOGLE_CLIENT_ID,
        "redirect_uri": callback_url(request),
        "response_type": "code",
        "scope": "openid email profile",
        "state": attempt["state"],
        "nonce": attempt["nonce"],
        "code_challenge": _code_challenge(attempt["verifier"]),
        "code_challenge_method": "S256",
        # Let someone with several Google accounts pick, instead of silently
        # using whichever one the browser happens to be signed in to.
        "prompt": "select_account",
    }
    return f"{AUTHORIZE_URL}?{urlencode(params)}"


def finish(request):
    """Check Google's redirect back and return ``(user, created, next_url)``.

    Raises :class:`GoogleSignInError` for anything that should not sign anyone in.
    """
    attempt = request.session.pop(SESSION_KEY, None)
    if not attempt:
        raise GoogleSignInError("no Google sign-in was started in this session")
    if not constant_time_compare(request.GET.get("state", ""), attempt["state"]):
        raise GoogleSignInError("state does not match the one sent to Google")
    code = request.GET.get("code")
    if not code:
        raise GoogleSignInError("Google returned no authorization code")

    tokens = exchange_code(code, attempt["verifier"], callback_url(request))
    claims = _checked_claims(tokens.get("id_token", ""), attempt["nonce"])
    user, created = _account_for(claims)
    return user, created, attempt["next"]


def exchange_code(code, verifier, redirect_uri):
    """Trade the authorization code for tokens at Google's token endpoint."""
    body = urlencode(
        {
            "grant_type": "authorization_code",
            "code": code,
            "code_verifier": verifier,
            "redirect_uri": redirect_uri,
            "client_id": settings.GOOGLE_CLIENT_ID,
            "client_secret": settings.GOOGLE_CLIENT_SECRET,
        }
    ).encode("ascii")
    request = Request(
        TOKEN_URL,
        data=body,
        headers={
            "Content-Type": "application/x-www-form-urlencoded",
            "Accept": "application/json",
        },
    )
    try:
        with urlopen(request, timeout=10) as response:
            tokens = json.load(response)
    except HTTPError as exc:
        # Google explains itself in the body (invalid_grant, redirect_uri_mismatch…);
        # it names the problem, never a secret, so it is worth keeping in the log.
        detail = exc.read(500).decode("utf-8", "replace")
        raise GoogleSignInError(f"token endpoint answered {exc.code}: {detail}") from exc
    except (URLError, TimeoutError, ValueError) as exc:
        raise GoogleSignInError(f"token endpoint unreachable or unreadable: {exc}") from exc
    if not isinstance(tokens, dict):
        raise GoogleSignInError("token endpoint returned something other than an object")
    return tokens


def _decode_unverified(token):
    """The claims of a JWT, signature unchecked (see the module docstring for why)."""
    try:
        payload = token.split(".")[1]
        payload += "=" * (-len(payload) % 4)
        claims = json.loads(base64.urlsafe_b64decode(payload))
    except (IndexError, ValueError) as exc:
        raise GoogleSignInError("malformed ID token") from exc
    if not isinstance(claims, dict):
        raise GoogleSignInError("ID token payload is not an object")
    return claims


def _checked_claims(id_token, nonce):
    claims = _decode_unverified(id_token)

    if claims.get("iss") not in ISSUERS:
        raise GoogleSignInError(f"unexpected issuer {claims.get('iss')!r}")
    audience = claims.get("aud")
    audiences = audience if isinstance(audience, list) else [audience]
    if settings.GOOGLE_CLIENT_ID not in audiences:
        raise GoogleSignInError("ID token was issued to a different client")
    expires = claims.get("exp")
    if not isinstance(expires, (int, float)) or expires <= time.time():
        raise GoogleSignInError("ID token has expired")
    if not constant_time_compare(str(claims.get("nonce", "")), nonce):
        raise GoogleSignInError("ID token nonce does not match this attempt")

    if not (claims.get("email") or "").strip():
        raise GoogleSignInError("ID token carries no e-mail address")
    if claims.get("email_verified") is not True:
        raise GoogleSignInError(
            "Google has not verified the address",
            user_message="Google tuto e-mailovou adresu neověřil, takže se s ní přihlásit nejde.",
        )
    return claims


def _account_for(claims):
    """The account for the verified address: ``(user, created)``."""
    User = get_user_model()
    email = claims["email"].strip()

    # Same rule as EmailBackend: never guess between two accounts that share an
    # address. The sign-up form stops that from arising; older data might not.
    matches = list(User._default_manager.filter(email__iexact=email)[:2])
    if len(matches) > 1:
        raise GoogleSignInError(
            "several accounts share the address",
            user_message="K tomuto e-mailu patří víc účtů. Přihlaste se prosím heslem.",
        )
    if matches:
        user = matches[0]
        if not user.is_active:
            raise GoogleSignInError(
                "account is deactivated", user_message="Tento účet je deaktivovaný."
            )
        return user, False

    user = User(
        username=unique_username(email),
        email=email,
        first_name=(claims.get("given_name") or "")[:150],
    )
    # No password: this account signs in through Google.
    user.set_unusable_password()
    user.save()
    return user, True
