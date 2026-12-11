"""Authentication routes blueprint."""

from urllib.parse import urljoin, urlparse

from flask import Blueprint, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required, login_user, logout_user
from sqlalchemy.exc import IntegrityError

from extensions import db
from models.user import ROLE_ADMIN, ROLE_EXAMINER, ROLE_STUDENT, User

auth_bp = Blueprint("auth", __name__, url_prefix="/auth")


def _is_safe_url(target: str) -> bool:
    """Verify redirect target stays on the same host."""
    if not target:
        return False
    ref_url = urlparse(request.host_url)
    test_url = urlparse(urljoin(request.host_url, target))
    return test_url.scheme in ("http", "https") and ref_url.netloc == test_url.netloc


def redirect_to_role_home(user: User):
    """Redirect an authenticated user to their role-specific landing page."""
    if user.role == ROLE_ADMIN:
        return redirect(url_for("admin.dashboard"))
    if user.role == ROLE_EXAMINER:
        if not user.is_approved:
            return redirect(url_for("auth.pending"))
        return redirect(url_for("examiner.dashboard"))
    return redirect(url_for("student.dashboard"))


def _generate_user_code(prefix: str) -> str:
    """Generate a sequential unique user code for a given role prefix."""
    count = User.query.filter(User.user_code.like(f"{prefix}-%")).count() + 1
    while True:
        candidate = f"{prefix}-{count:04d}"
        if not User.query.filter_by(user_code=candidate).first():
            return candidate
        count += 1


@auth_bp.route("/login", methods=["GET", "POST"])
def login():
    """Authenticate Admin, Examiner, or Student accounts."""
    if current_user.is_authenticated:
        return redirect_to_role_home(current_user)

    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")

        user = User.query.filter_by(email=email).first()
        if user is None or not user.check_password(password):
            flash("Invalid email or password.", "danger")
            return render_template("auth/login.html", email=email), 401

        if not user.is_active:
            flash("Your account has been deactivated. Contact the administrator.", "danger")
            return render_template("auth/login.html", email=email), 403

        login_user(user)
        if user.role == ROLE_EXAMINER and not user.is_approved:
            flash("Your examiner registration is awaiting administrator approval.", "warning")
            return redirect(url_for("auth.pending"))

        next_url = request.args.get("next") or request.form.get("next")
        if next_url and _is_safe_url(next_url):
            return redirect(next_url)

        flash(f"Welcome back, {user.full_name}.", "success")
        return redirect_to_role_home(user)

    return render_template("auth/login.html")


@auth_bp.route("/register/student", methods=["GET", "POST"])
def register_student():
    """Public self-registration for student accounts."""
    if current_user.is_authenticated:
        return redirect_to_role_home(current_user)

    if request.method == "POST":
        full_name = request.form.get("full_name", "").strip()
        email = request.form.get("email", "").strip().lower()
        user_code = request.form.get("user_code", "").strip().upper()
        department = request.form.get("department", "").strip() or None
        phone = request.form.get("phone", "").strip() or None
        password = request.form.get("password", "")
        confirm_password = request.form.get("confirm_password", "")

        form_data = {
            "full_name": full_name,
            "email": email,
            "user_code": user_code,
            "department": department or "",
            "phone": phone or "",
        }

        error = _validate_registration_inputs(full_name, email, password, confirm_password, user_code)
        if error:
            flash(error, "danger")
            return render_template("auth/register_student.html", form=form_data), 400

        student = User(
            user_code=user_code or _generate_user_code("STU"),
            full_name=full_name,
            email=email,
            role=ROLE_STUDENT,
            department=department,
            phone=phone,
            is_approved=True,
            is_active=True,
        )
        student.set_password(password)
        try:
            db.session.add(student)
            db.session.commit()
        except IntegrityError:
            db.session.rollback()
            flash("An account with that email or ID already exists.", "danger")
            return render_template("auth/register_student.html", form=form_data), 400

        flash("Student registration successful. Please sign in.", "success")
        return redirect(url_for("auth.login"))

    return render_template("auth/register_student.html", form={})


@auth_bp.route("/register/examiner", methods=["GET", "POST"])
def register_examiner():
    """Public self-registration for examiner accounts (requires admin approval)."""
    if current_user.is_authenticated:
        return redirect_to_role_home(current_user)

    if request.method == "POST":
        full_name = request.form.get("full_name", "").strip()
        email = request.form.get("email", "").strip().lower()
        user_code = request.form.get("user_code", "").strip().upper()
        department = request.form.get("department", "").strip()
        phone = request.form.get("phone", "").strip()
        password = request.form.get("password", "")
        confirm_password = request.form.get("confirm_password", "")

        form_data = {
            "full_name": full_name,
            "email": email,
            "user_code": user_code,
            "department": department,
            "phone": phone,
        }

        error = _validate_registration_inputs(full_name, email, password, confirm_password, user_code)
        if not error and (not department or not phone):
            error = "Department and contact phone are required for examiner registration."
        if error:
            flash(error, "danger")
            return render_template("auth/register_examiner.html", form=form_data), 400

        examiner = User(
            user_code=user_code or _generate_user_code("EXM"),
            full_name=full_name,
            email=email,
            role=ROLE_EXAMINER,
            department=department,
            phone=phone,
            is_approved=False,
            is_active=True,
        )
        examiner.set_password(password)
        try:
            db.session.add(examiner)
            db.session.commit()
        except IntegrityError:
            db.session.rollback()
            flash("An account with that email or ID already exists.", "danger")
            return render_template("auth/register_examiner.html", form=form_data), 400

        flash(
            "Examiner registration submitted. An administrator must approve your account before dashboard access.",
            "info",
        )
        return redirect(url_for("auth.login"))

    return render_template("auth/register_examiner.html", form={})


@auth_bp.route("/pending")
@login_required
def pending():
    """Display pending-approval notice for unapproved examiners."""
    if current_user.role != ROLE_EXAMINER or current_user.is_approved:
        return redirect_to_role_home(current_user)
    return render_template("auth/pending.html")


@auth_bp.route("/logout", methods=["POST"])
@login_required
def logout():
    """Sign out the current user."""
    logout_user()
    flash("You have been signed out.", "info")
    return redirect(url_for("auth.login"))


def _validate_registration_inputs(
    full_name: str,
    email: str,
    password: str,
    confirm_password: str,
    user_code: str,
) -> str | None:
    """Validate common self-registration fields and uniqueness."""
    if not full_name or not email or not password:
        return "Full name, email, and password are required."
    if "@" not in email or "." not in email.split("@")[-1]:
        return "Please enter a valid email address."
    if len(password) < 6:
        return "Password must be at least 6 characters long."
    if password != confirm_password:
        return "Passwords do not match."
    if User.query.filter_by(email=email).first():
        return "An account with this email already exists."
    if user_code and User.query.filter_by(user_code=user_code).first():
        return "This Roll Number / ID is already registered."
    return None
