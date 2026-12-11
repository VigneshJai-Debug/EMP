"""Student routes blueprint."""

from flask import Blueprint, render_template

from models.user import ROLE_STUDENT
from routes.decorators import role_required

student_bp = Blueprint("student", __name__, url_prefix="/student")


@student_bp.route("/dashboard")
@role_required(ROLE_STUDENT)
def dashboard():
    """Student dashboard entry point."""
    return render_template("student/dashboard.html")
