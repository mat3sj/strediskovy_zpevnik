import logging

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import login
from django.contrib.auth.views import LoginView, LogoutView
from django.http import Http404
from django.shortcuts import redirect, render
from django.views.decorators.http import require_GET

from . import google
from .forms import EmailAuthenticationForm, EmailSignupForm

logger = logging.getLogger(__name__)


class EmailLoginView(LoginView):
    """Sign in with an e-mail address."""

    template_name = "accounts/login.html"
    authentication_form = EmailAuthenticationForm
    redirect_authenticated_user = True

    def get_context_data(self, **kwargs):
        return super().get_context_data(google_login_enabled=google.is_enabled(), **kwargs)


class SongbookLogoutView(LogoutView):
    """Sign out (POST only, as Django requires since 5.0)."""

    def post(self, request, *args, **kwargs):
        messages.success(request, "Odhlášeno.")
        return super().post(request, *args, **kwargs)


def signup(request):
    """Create an account and sign straight in."""
    if request.user.is_authenticated:
        return redirect("songs:song_list")

    form = EmailSignupForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        user = form.save()
        # Several backends are configured, so name the one that vouched for the
        # new user — login() cannot infer it without an authenticate() call.
        login(request, user, backend="accounts.backends.EmailBackend")
        messages.success(request, "Vítej v zpěvníku!")
        return redirect("songs:song_list")

    return render(
        request,
        "accounts/signup.html",
        {"form": form, "google_login_enabled": google.is_enabled()},
    )


@require_GET
def google_login(request):
    """Send the browser to Google to pick an account (see accounts/google.py)."""
    if not google.is_enabled():
        raise Http404("Přihlášení přes Google není nastavené.")
    return redirect(google.start(request, next_url=request.GET.get("next", "")))


@require_GET
def google_callback(request):
    """Google sends the browser back here, with a code or with the reason it did not."""
    if not google.is_enabled():
        raise Http404("Přihlášení přes Google není nastavené.")

    if request.GET.get("error"):
        # Cancelled on Google's screen (access_denied) or refused by Google.
        request.session.pop(google.SESSION_KEY, None)
        messages.info(request, "Přihlášení přes Google bylo zrušeno.")
        return redirect("accounts:login")

    try:
        user, created, next_url = google.finish(request)
    except google.GoogleSignInError as exc:
        logger.warning("Google sign-in refused: %s", exc)
        messages.error(request, exc.user_message)
        return redirect("accounts:login")

    # Google vouched for the user, not a password backend, so name the plain one
    # whose get_user() restores the session on later requests.
    login(request, user, backend="django.contrib.auth.backends.ModelBackend")
    messages.success(request, "Vítej v zpěvníku!" if created else "Přihlášeno přes Google.")
    return redirect(next_url or settings.LOGIN_REDIRECT_URL)
