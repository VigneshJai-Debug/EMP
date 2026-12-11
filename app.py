"""Application entry point and factory for the Examination Management Portal."""

import os

from flask import Flask, jsonify, render_template

from config import Config
from extensions import db, login_manager
from routes import register_blueprints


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

    @app.route("/")
    def index():
        """Minimal landing page confirming the portal setup is running."""
        return render_template("index.html")

    @app.route("/health")
    def health():
        """Basic health-check endpoint."""
        return jsonify({"status": "ok", "service": "emp"}), 200

    @app.cli.command("init-db")
    def init_db_command():
        """Create database tables within the Flask application context."""
        with app.app_context():
            db.create_all()
        print("Initialized the database.")

    return app


app = create_app()

if __name__ == "__main__":
    app.run(debug=True)
