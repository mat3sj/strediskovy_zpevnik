from django.contrib import messages
from django.contrib.auth import login
from django.contrib.auth.views import LoginView, LogoutView
from django.shortcuts import redirect, render

from .forms import EmailAuthenticationForm, EmailSignupForm


class EmailLoginView(LoginView):
    """Sign in with an e-mail address."""

    template_name = "accounts/login.html"
    authentication_form = EmailAuthenticationForm
    redirect_authenticated_user = True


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

    return render(request, "accounts/signup.html", {"form": form})
