"""Route blueprints package and registration helper."""

from .admin import admin_bp
from .auth import auth_bp
from .examiner import examiner_bp
from .student import student_bp

BLUEPRINTS = (
    auth_bp,
    admin_bp,
    examiner_bp,
    student_bp,
)


def register_blueprints(app):
    """Register all application route blueprints on the Flask app."""
    for blueprint in BLUEPRINTS:
        app.register_blueprint(blueprint)


__all__ = [
    "auth_bp",
    "admin_bp",
    "examiner_bp",
    "student_bp",
    "register_blueprints",
]
