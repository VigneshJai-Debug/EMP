"""Authorization decorators and CSRF helpers for route handlers."""

import secrets
from functools import wraps

from flask import abort, current_app, flash, redirect, request, session, url_for
from flask_login import current_user, logout_user

from models.user import ROLE_EXAMINER


def get_csrf_token() -> str:
    """Return or generate a per-session CSRF token."""
    token = session.get("_csrf_token")
    if not token:
        token = secrets.token_urlsafe(32)
        session["_csrf_token"] = token
    return token


def validate_csrf_request() -> None:
    """Validate CSRF token for state-changing requests when enabled."""
    if not current_app.config.get("CSRF_ENABLED", True):
        return
    if request.method not in ("POST", "PUT", "PATCH", "DELETE"):
        return

    expected = session.get("_csrf_token")
    submitted = request.form.get("csrf_token") or request.headers.get("X-CSRFToken")
    if not expected or not submitted or not secrets.compare_digest(expected, submitted):
        abort(403, description="Invalid or missing CSRF token.")


def role_required(*roles: str):
    """Ensure the current user is authenticated, active, and holds an allowed role."""

    def decorator(view_func):
        @wraps(view_func)
        def wrapped(*args, **kwargs):
            if not current_user.is_authenticated:
                return current_app.login_manager.unauthorized()
            if not current_user.is_active:
                logout_user()
                flash("Your account has been deactivated. Contact the administrator.", "danger")
                return redirect(url_for("auth.login"))
            if current_user.role not in roles:
                abort(403)
            return view_func(*args, **kwargs)

        return wrapped

    return decorator


def approved_examiner_required(view_func):
    """Ensure the current user is an active and admin-approved examiner."""

    @wraps(view_func)
    @role_required(ROLE_EXAMINER)
    def wrapped(*args, **kwargs):
        if not current_user.is_approved:
            flash("Your examiner account is pending administrator approval.", "warning")
            return redirect(url_for("auth.pending"))
        return view_func(*args, **kwargs)

    return wrapped
