"""Application configuration for the Examination Management Portal."""

import os


class Config:
    """Base configuration with environment-backed settings and dev fallbacks."""

    SECRET_KEY = os.environ.get("SECRET_KEY", "dev-secret-key-change-in-production")

    # Relative SQLite path resolved by Flask-SQLAlchemy inside app.instance_path
    SQLALCHEMY_DATABASE_URI = os.environ.get("DATABASE_URL", "sqlite:///emp.db")
    SQLALCHEMY_TRACK_MODIFICATIONS = False

    # Session security defaults
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"
    SESSION_COOKIE_SECURE = os.environ.get("SESSION_COOKIE_SECURE", "false").lower() == "true"
    CSRF_ENABLED = True

    # Programmatic Admin seed credentials (development fallbacks only)
    ADMIN_EMAIL = os.environ.get("ADMIN_EMAIL", "admin@emp.local")
    ADMIN_PASSWORD = os.environ.get("ADMIN_PASSWORD", "admin123")
    ADMIN_NAME = os.environ.get("ADMIN_NAME", "System Administrator")

