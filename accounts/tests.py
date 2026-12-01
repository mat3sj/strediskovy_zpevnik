"""Sign in with Google: the redirect out, and every check on the way back.

Google itself is never contacted. The token exchange is the one network call, and
the tests replace it with a canned token response, so what they exercise is this
app's half of the protocol: what it sends, and what it refuses to accept.
"""

import base64
import hashlib
import io
import json
import secrets
import time
from unittest import mock
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlsplit

from django.contrib.auth import get_user_model
from django.contrib.messages import get_messages
from django.test import TestCase, override_settings
from django.urls import reverse

from . import google, views

CLIENT_ID = "1234-test.apps.googleusercontent.com"
CALLBACK = "http://testserver/ucet/prihlaseni/google/callback/"


def _id_token(claims):
    """An unsigned JWT; the app never checks the signature of a token it fetched itself."""

    def part(data):
        return base64.urlsafe_b64encode(json.dumps(data).encode()).rstrip(b"=").decode()

    return f"{part({'alg': 'RS256', 'typ': 'JWT'})}.{part(claims)}.signature"


@override_settings(GOOGLE_CLIENT_ID=CLIENT_ID, GOOGLE_CLIENT_SECRET="test-secret")
class GoogleSignInTests(TestCase):
    def setUp(self):
        # Every refusal is logged with its reason; capture instead of printing.
        self.log = self.enterContext(mock.patch.object(views, "logger"))

    def _start(self, next_url=None):
        """Click the button; return Google's URL parameters."""
        response = self.client.get(
            reverse("accounts:google_login"), {"next": next_url} if next_url else {}
        )
        self.assertEqual(response.status_code, 302)
        location = urlsplit(response["Location"])
        self.assertEqual(f"{location.scheme}://{location.netloc}{location.path}", google.AUTHORIZE_URL)
        return {key: values[0] for key, values in parse_qs(location.query).items()}

    def _claims(self, params, **changes):
        claims = {
            "iss": "https://accounts.google.com",
            "aud": CLIENT_ID,
            "exp": int(time.time()) + 300,
            "nonce": params["nonce"],
            "sub": "109876543210",
            "email": "zpevak@example.com",
            "email_verified": True,
            "given_name": "Jana",
        }
        claims.update(changes)
        return {key: value for key, value in claims.items() if value is not None}

    def _come_back(self, params, state=None, **claim_changes):
        """Return from Google with a code; the token endpoint answers with these claims."""
        tokens = {"id_token": _id_token(self._claims(params, **claim_changes))}
        with mock.patch.object(google, "exchange_code", return_value=tokens) as exchange:
            response = self.client.get(
                reverse("accounts:google_callback"),
                {"state": params["state"] if state is None else state, "code": "auth-code"},
            )
        return response, exchange

    def _signed_in_user_id(self):
        return self.client.session.get("_auth_user_id")

    def _messages(self, response):
        return [str(m) for m in get_messages(response.wsgi_request)]

    def assertRefused(self, response, message=google.GENERIC_FAILURE):
        self.assertRedirects(response, reverse("accounts:login"), fetch_redirect_response=False)
        self.assertIsNone(self._signed_in_user_id())
        self.assertIn(message, self._messages(response))
        self.assertTrue(self.log.warning.called, "the reason must reach the log")
        self.log.reset_mock()

    # -- the way out ----------------------------------------------------------

    def test_button_sends_the_browser_to_google_with_pkce_state_and_nonce(self):
        params = self._start()
        attempt = self.client.session[google.SESSION_KEY]

        self.assertEqual(params["client_id"], CLIENT_ID)
        self.assertEqual(params["redirect_uri"], CALLBACK)
        self.assertEqual(params["response_type"], "code")
        self.assertEqual(params["scope"], "openid email profile")
        self.assertEqual(params["state"], attempt["state"])
        self.assertEqual(params["nonce"], attempt["nonce"])
        self.assertEqual(params["code_challenge_method"], "S256")
        expected = base64.urlsafe_b64encode(
            hashlib.sha256(attempt["verifier"].encode()).digest()
        ).rstrip(b"=").decode()
        self.assertEqual(params["code_challenge"], expected)
        self.assertNotIn(attempt["verifier"], str(params), "the verifier must stay on the server")

    def test_each_attempt_gets_fresh_secrets(self):
        first = self._start()
        second = self._start()
        for key in ("state", "nonce", "code_challenge"):
            self.assertNotEqual(first[key], second[key])

    # -- the way back ---------------------------------------------------------

    def test_a_new_address_gets_an_account_and_is_signed_in(self):
        response, _ = self._come_back(self._start())

        self.assertRedirects(response, reverse("songs:song_list"), fetch_redirect_response=False)
        user = get_user_model().objects.get(email="zpevak@example.com")
        self.assertEqual(self._signed_in_user_id(), str(user.pk))
        self.assertEqual(user.first_name, "Jana")
        self.assertEqual(user.username, "zpevak")
        self.assertFalse(user.has_usable_password())
        self.assertIn("Vítej v zpěvníku!", self._messages(response))

    def test_an_existing_account_is_matched_by_address_ignoring_case(self):
        password = secrets.token_urlsafe()
        existing = get_user_model().objects.create_user(
            username="jana", email="Zpevak@Example.com", password=password
        )
        response, _ = self._come_back(self._start(), email="zpevak@EXAMPLE.com")

        self.assertEqual(self._signed_in_user_id(), str(existing.pk))
        self.assertEqual(get_user_model().objects.count(), 1)
        existing.refresh_from_db()
        self.assertTrue(existing.check_password(password), "the password must keep working")
        self.assertIn("Přihlášeno přes Google.", self._messages(response))

    def test_the_code_is_exchanged_with_the_verifier_and_the_same_redirect_uri(self):
        params = self._start()
        verifier = self.client.session[google.SESSION_KEY]["verifier"]
        _, exchange = self._come_back(params)
        exchange.assert_called_once_with("auth-code", verifier, CALLBACK)

    def test_next_is_honoured(self):
        response, _ = self._come_back(self._start(next_url="/sbirky/"))
        self.assertRedirects(response, "/sbirky/", fetch_redirect_response=False)

    def test_an_offsite_next_is_ignored(self):
        response, _ = self._come_back(self._start(next_url="https://evil.example/"))
        self.assertRedirects(response, reverse("songs:song_list"), fetch_redirect_response=False)

    # -- what must not sign anyone in -----------------------------------------

    def test_a_forged_state_is_refused_before_the_code_is_used(self):
        response, exchange = self._come_back(self._start(), state="forged")
        self.assertRefused(response)
        exchange.assert_not_called()

    def test_a_callback_nobody_started_is_refused(self):
        response, exchange = self._come_back({"state": "x", "nonce": "y"})
        self.assertRefused(response)
        exchange.assert_not_called()

    def test_a_callback_works_only_once(self):
        params = self._start()
        self._come_back(params)
        self.client.logout()
        response, exchange = self._come_back(params)
        self.assertRefused(response)
        exchange.assert_not_called()

    def test_tokens_that_fail_a_check_are_refused(self):
        cases = {
            "another issuer": {"iss": "https://evil.example"},
            "another client": {"aud": "someone-else.apps.googleusercontent.com"},
            "expired": {"exp": int(time.time()) - 1},
            "no expiry": {"exp": None},
            "another attempt's nonce": {"nonce": "replayed"},
            "no address": {"email": None},
        }
        for label, changes in cases.items():
            with self.subTest(label):
                response, _ = self._come_back(self._start(), **changes)
                self.assertRefused(response)
        self.assertFalse(get_user_model().objects.exists())

    def test_an_address_google_has_not_verified_is_refused(self):
        for value in (False, None, "true"):
            with self.subTest(email_verified=value):
                response, _ = self._come_back(self._start(), email_verified=value)
                self.assertRefused(
                    response,
                    "Google tuto e-mailovou adresu neověřil, takže se s ní přihlásit nejde.",
                )

    def test_a_malformed_id_token_is_refused(self):
        a_list = base64.urlsafe_b64encode(b"[1]").decode()
        for token in ("", "not-a-jwt", "a.!!!.c", f"a.{a_list}.c"):
            with self.subTest(token=token):
                params = self._start()
                with mock.patch.object(google, "exchange_code", return_value={"id_token": token}):
                    response = self.client.get(
                        reverse("accounts:google_callback"), {"state": params["state"], "code": "c"}
                    )
                self.assertRefused(response)

    def test_a_deactivated_account_stays_out(self):
        get_user_model().objects.create_user(
            username="jana", email="zpevak@example.com", password="x", is_active=False
        )
        response, _ = self._come_back(self._start())
        self.assertRefused(response, "Tento účet je deaktivovaný.")

    def test_an_address_shared_by_two_accounts_is_not_guessed(self):
        for name in ("a", "b"):
            get_user_model().objects.create_user(username=name, email="zpevak@example.com")
        response, _ = self._come_back(self._start())
        self.assertRefused(response, "K tomuto e-mailu patří víc účtů. Přihlaste se prosím heslem.")

    def test_cancelling_on_googles_screen_returns_to_the_login_page(self):
        self._start()
        response = self.client.get(
            reverse("accounts:google_callback"), {"error": "access_denied", "state": "x"}
        )
        self.assertRedirects(response, reverse("accounts:login"), fetch_redirect_response=False)
        self.assertNotIn(google.SESSION_KEY, self.client.session)
        self.assertIn("Přihlášení přes Google bylo zrušeno.", self._messages(response))

    def test_a_failing_token_endpoint_shows_a_message_instead_of_an_error_page(self):
        params = self._start()
        with mock.patch.object(
            google, "exchange_code", side_effect=google.GoogleSignInError("token endpoint down")
        ):
            response = self.client.get(
                reverse("accounts:google_callback"), {"state": params["state"], "code": "c"}
            )
        self.assertRefused(response)

    # -- the pages ------------------------------------------------------------

    def test_login_and_signup_pages_show_the_button(self):
        for name in ("accounts:login", "accounts:signup"):
            with self.subTest(name):
                self.assertContains(self.client.get(reverse(name)), "Pokračovat přes Google")

    def test_the_button_carries_next_through(self):
        response = self.client.get(reverse("accounts:login"), {"next": "/sbirky/"})
        self.assertContains(response, f"{reverse('accounts:google_login')}?next=/sbirky/")


@override_settings(GOOGLE_CLIENT_ID="", GOOGLE_CLIENT_SECRET="")
class GoogleSignInDisabledTests(TestCase):
    def test_without_credentials_there_is_no_button_and_no_endpoint(self):
        self.assertNotContains(self.client.get(reverse("accounts:login")), "Pokračovat přes Google")
        self.assertNotContains(self.client.get(reverse("accounts:signup")), "Pokračovat přes Google")
        self.assertEqual(self.client.get(reverse("accounts:google_login")).status_code, 404)
        self.assertEqual(self.client.get(reverse("accounts:google_callback")).status_code, 404)


@override_settings(GOOGLE_CLIENT_ID=CLIENT_ID, GOOGLE_CLIENT_SECRET="test-secret")
class TokenExchangeTests(TestCase):
    """The one real HTTP call, with urlopen replaced."""

    def test_the_request_carries_the_code_verifier_and_client_credentials(self):
        response = io.BytesIO(json.dumps({"id_token": "t"}).encode())
        with mock.patch.object(google, "urlopen", return_value=response) as urlopen:
            tokens = google.exchange_code("the-code", "the-verifier", CALLBACK)

        self.assertEqual(tokens, {"id_token": "t"})
        request = urlopen.call_args.args[0]
        self.assertEqual(request.full_url, google.TOKEN_URL)
        self.assertEqual(request.get_method(), "POST")
        body = {key: values[0] for key, values in parse_qs(request.data.decode()).items()}
        self.assertEqual(
            body,
            {
                "grant_type": "authorization_code",
                "code": "the-code",
                "code_verifier": "the-verifier",
                "redirect_uri": CALLBACK,
                "client_id": CLIENT_ID,
                "client_secret": "test-secret",
            },
        )
        self.assertIn("timeout", urlopen.call_args.kwargs)

    def test_googles_error_ends_up_in_the_exception(self):
        error = HTTPError(
            google.TOKEN_URL, 400, "Bad Request", {}, io.BytesIO(b'{"error": "invalid_grant"}')
        )
        with mock.patch.object(google, "urlopen", side_effect=error):
            with self.assertRaisesMessage(google.GoogleSignInError, "invalid_grant"):
                google.exchange_code("c", "v", CALLBACK)

    def test_an_unreachable_endpoint_is_a_sign_in_error(self):
        with mock.patch.object(google, "urlopen", side_effect=TimeoutError("timed out")):
            with self.assertRaises(google.GoogleSignInError):
                google.exchange_code("c", "v", CALLBACK)
