"""Shared Flask extension instances initialized in the application factory."""

from datetime import datetime

from flask_login import LoginManager
from flask_sqlalchemy import SQLAlchemy

db = SQLAlchemy()

login_manager = LoginManager()
login_manager.session_protection = "strong"
login_manager.login_view = "auth.login"
login_manager.login_message = "Please sign in to access this page."
login_manager.login_message_category = "warning"


def local_now() -> datetime:
    """Return current local naive datetime truncated to seconds for consistent comparisons."""
    return datetime.now().replace(microsecond=0)


@login_manager.user_loader
def load_user(user_id):
    """Load an active user by ID for Flask-Login session management."""
    from models.user import User

    try:
        uid = int(user_id)
    except (TypeError, ValueError):
        return None

    user = db.session.get(User, uid)
    if user is None or not user.is_active:
        return None
    return user
