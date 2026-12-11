"""Application entry point and factory for the Examination Management Portal."""

import os
import sqlite3

from flask import Flask, jsonify, render_template
from flask_login import current_user
from sqlalchemy import event
from sqlalchemy.engine import Engine

from config import Config
from extensions import db, login_manager
from routes import register_blueprints
from routes.auth import redirect_to_role_home
from routes.decorators import get_csrf_token, validate_csrf_request


@event.listens_for(Engine, "connect")
def _enable_sqlite_foreign_keys(dbapi_connection, _connection_record):
    """Ensure SQLite enforces foreign key constraints on every connection."""
    if isinstance(dbapi_connection, sqlite3.Connection):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()


def seed_admin(app: Flask) -> None:
    """Programmatically seed the default Administrator account if none exists."""
    from models.user import ROLE_ADMIN, User

    if User.query.filter_by(role=ROLE_ADMIN).first() is not None:
        return

    admin_email = app.config["ADMIN_EMAIL"].strip().lower()
    admin_password = app.config["ADMIN_PASSWORD"]
    admin_name = app.config.get("ADMIN_NAME", "System Administrator")

    admin = User(
        user_code="ADM-0001",
        full_name=admin_name,
        email=admin_email,
        role=ROLE_ADMIN,
        is_approved=True,
        is_active=True,
    )
    admin.set_password(admin_password)
    db.session.add(admin)
    db.session.commit()


def init_database(app: Flask) -> None:
    """Create all SQLite tables and seed the admin account inside app context."""
    import models  # noqa: F401  Ensure all ORM models are registered on db.metadata

    with app.app_context():
        db.create_all()
        seed_admin(app)


def create_app(config_class=Config):
    """Create and configure the Flask application instance."""
    app = Flask(
        __name__,
        instance_relative_config=True,
        template_folder="templates",
        static_folder="static",
    )
    app.config.from_object(config_class)

    os.makedirs(app.instance_path, exist_ok=True)

    db.init_app(app)
    login_manager.init_app(app)

    register_blueprints(app)

    @app.before_request
    def _csrf_protect():
        validate_csrf_request()

    @app.context_processor
    def _inject_csrf():
        return {"csrf_token": get_csrf_token}

    @app.route("/")
    def index():
        """Landing page for anonymous visitors; redirects signed-in users to their portal."""
        if current_user.is_authenticated:
            return redirect_to_role_home(current_user)
        return render_template("index.html")

    @app.route("/health")
    def health():
        """Basic health-check endpoint."""
        return jsonify({"status": "ok", "service": "emp"}), 200

    @app.errorhandler(403)
    def forbidden(error):
        return (
            render_template(
                "error.html",
                code=403,
                title="Access Denied",
                message=getattr(error, "description", None)
                or "You do not have permission to access this resource.",
            ),
            403,
        )

    @app.errorhandler(404)
    def not_found(_error):
        return (
            render_template(
                "error.html",
                code=404,
                title="Page Not Found",
                message="The requested page could not be found.",
            ),
            404,
        )

    @app.errorhandler(500)
    def server_error(_error):
        db.session.rollback()
        return (
            render_template(
                "error.html",
                code=500,
                title="Internal Server Error",
                message="An unexpected error occurred. Please try again later.",
            ),
            500,
        )

    @app.cli.command("init-db")
    def init_db_command():
        """Create database tables and seed admin within the Flask application context."""
        init_database(app)
        print("Initialized the database and verified admin seed.")

    return app


app = create_app()

if __name__ == "__main__":
    init_database(app)
    app.run(debug=True)
