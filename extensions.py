"""Shared Flask extension instances initialized in the application factory."""

from flask_login import LoginManager
from flask_sqlalchemy import SQLAlchemy

db = SQLAlchemy()

login_manager = LoginManager()
login_manager.session_protection = "strong"
# Enable login_view once authentication routes are implemented:
# login_manager.login_view = "auth.login"


@login_manager.user_loader
def load_user(user_id):
    """Placeholder user loader until the User model is implemented."""
    return None
