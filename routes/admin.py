"""Administrator routes blueprint."""

from datetime import datetime

from flask import Blueprint, abort, flash, redirect, render_template, request, url_for

from extensions import db
from models import Course, Examination, ExaminerAssignment, RubricCriterion, User
from models.examination import EXAM_STATUSES
from models.slot import SLOT_STATUSES
from models.user import ROLE_ADMIN, ROLE_EXAMINER
from routes.decorators import role_required
from services.scheduling_service import query_slots
from services.admin_service import (
    ALLOWED_STATUS_TRANSITIONS,
    add_rubric_criterion,
    approve_examiner,
    assign_examiner_to_exam,
    delete_course,
    delete_examination,
    delete_rubric_criterion,
    get_dashboard_stats,
    move_rubric_criterion,
    query_assignments,
    query_courses,
    query_examinations,
    query_examiners,
    reject_examiner,
    remove_examiner_assignment,
    save_course,
    save_examination,
    toggle_course_active,
    toggle_examiner_active,
    transition_examination_status,
    update_rubric_criterion,
)

admin_bp = Blueprint("admin", __name__, url_prefix="/admin")


def _parse_int(value: str | None) -> int | None:
    try:
        return int(value) if value not in (None, "") else None
    except ValueError:
        return None


def _parse_float(value: str | None) -> float | None:
    try:
        return float(value) if value not in (None, "") else None
    except ValueError:
        return None


def _parse_datetime_local(value: str | None) -> datetime | None:
    if not value:
        return None
    for fmt in ("%Y-%m-%dT%H:%M", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M"):
        try:
            return datetime.strptime(value.strip(), fmt)
        except ValueError:
            continue
    return None


# ---------------------------------------------------------------------------
# Dashboard
# ---------------------------------------------------------------------------


@admin_bp.route("/dashboard")
@role_required(ROLE_ADMIN)
def dashboard():
    """Administrator dashboard with live database statistics."""
    stats = get_dashboard_stats()
    recent_exams = Examination.query.order_by(Examination.created_at.desc(), Examination.id.desc()).limit(5).all()
    pending_examiners = (
        User.query.filter_by(role=ROLE_EXAMINER, is_approved=False, is_active=True)
        .order_by(User.created_at.desc())
        .limit(5)
        .all()
    )
    return render_template(
        "admin/dashboard.html",
        stats=stats,
        recent_exams=recent_exams,
        pending_examiners=pending_examiners,
    )


# ---------------------------------------------------------------------------
# Course Management
# ---------------------------------------------------------------------------


@admin_bp.route("/courses")
@role_required(ROLE_ADMIN)
def courses():
    """List, search, and filter courses."""
    search = request.args.get("q", "").strip()
    status_filter = request.args.get("status", "all")
    page = _parse_int(request.args.get("page")) or 1
    pagination = query_courses(search=search, status_filter=status_filter, page=page)
    return render_template(
        "admin/courses.html",
        pagination=pagination,
        courses=pagination.items,
        search=search,
        status_filter=status_filter,
    )


@admin_bp.route("/courses/new", methods=["GET", "POST"])
@role_required(ROLE_ADMIN)
def create_course():
    """Create a new course."""
    if request.method == "POST":
        code = request.form.get("code", "")
        name = request.form.get("name", "")
        description = request.form.get("description", "")
        is_active = request.form.get("is_active") == "on"

        course, error = save_course(None, code, name, description, is_active)
        if error:
            flash(error, "danger")
            return (
                render_template(
                    "admin/course_form.html",
                    course=None,
                    form={"code": code, "name": name, "description": description, "is_active": is_active},
                ),
                400,
            )
        flash(f"Course '{course.code}' created successfully.", "success")
        return redirect(url_for("admin.courses"))

    return render_template("admin/course_form.html", course=None, form={"is_active": True})


@admin_bp.route("/courses/<int:course_id>")
@role_required(ROLE_ADMIN)
def course_detail(course_id: int):
    """View individual course details and its examinations."""
    course = db.get_or_404(Course, course_id)
    exams = course.examinations.order_by(Examination.created_at.desc()).all()
    return render_template("admin/course_detail.html", course=course, examinations=exams)


@admin_bp.route("/courses/<int:course_id>/edit", methods=["GET", "POST"])
@role_required(ROLE_ADMIN)
def edit_course(course_id: int):
    """Edit existing course details."""
    course = db.get_or_404(Course, course_id)
    if request.method == "POST":
        code = request.form.get("code", "")
        name = request.form.get("name", "")
        description = request.form.get("description", "")
        is_active = request.form.get("is_active") == "on"

        updated, error = save_course(course, code, name, description, is_active)
        if error:
            flash(error, "danger")
            return (
                render_template(
                    "admin/course_form.html",
                    course=course,
                    form={"code": code, "name": name, "description": description, "is_active": is_active},
                ),
                400,
            )
        flash(f"Course '{updated.code}' updated successfully.", "success")
        return redirect(url_for("admin.course_detail", course_id=updated.id))

    form = {
        "code": course.code,
        "name": course.name,
        "description": course.description or "",
        "is_active": course.is_active,
    }
    return render_template("admin/course_form.html", course=course, form=form)


@admin_bp.route("/courses/<int:course_id>/toggle-active", methods=["POST"])
@role_required(ROLE_ADMIN)
def toggle_course(course_id: int):
    """Activate or deactivate a course."""
    course = db.get_or_404(Course, course_id)
    new_state = toggle_course_active(course)
    state_label = "activated" if new_state else "deactivated"
    flash(f"Course '{course.code}' {state_label}.", "success")
    return redirect(request.referrer or url_for("admin.courses"))


@admin_bp.route("/courses/<int:course_id>/delete", methods=["POST"])
@role_required(ROLE_ADMIN)
def remove_course(course_id: int):
    """Delete a course only if no examinations depend on it."""
    course = db.get_or_404(Course, course_id)
    error = delete_course(course)
    if error:
        flash(error, "danger")
        return redirect(url_for("admin.course_detail", course_id=course.id))
    flash(f"Course '{course.code}' deleted.", "success")
    return redirect(url_for("admin.courses"))


# ---------------------------------------------------------------------------
# Examination Management
# ---------------------------------------------------------------------------


@admin_bp.route("/examinations")
@role_required(ROLE_ADMIN)
def examinations():
    """List, search, and filter examinations."""
    search = request.args.get("q", "").strip()
    status_filter = request.args.get("status", "all")
    course_id = _parse_int(request.args.get("course_id"))
    page = _parse_int(request.args.get("page")) or 1

    pagination = query_examinations(
        search=search,
        status_filter=status_filter,
        course_id=course_id,
        page=page,
    )
    all_courses = Course.query.order_by(Course.code.asc()).all()
    return render_template(
        "admin/examinations.html",
        pagination=pagination,
        examinations=pagination.items,
        courses=all_courses,
        exam_statuses=EXAM_STATUSES,
        search=search,
        status_filter=status_filter,
        course_id=course_id,
    )


@admin_bp.route("/examinations/new", methods=["GET", "POST"])
@role_required(ROLE_ADMIN)
def create_examination():
    """Create a new examination under an active course."""
    active_courses = Course.query.filter_by(is_active=True).order_by(Course.code.asc()).all()
    if request.method == "POST":
        raw = request.form
        data = {
            "course_id": _parse_int(raw.get("course_id")),
            "title": raw.get("title", ""),
            "exam_type": raw.get("exam_type", ""),
            "description": raw.get("description", ""),
            "duration_minutes": _parse_int(raw.get("duration_minutes")),
            "max_marks": _parse_float(raw.get("max_marks")),
            "slot_creation_start": _parse_datetime_local(raw.get("slot_creation_start")),
            "slot_creation_end": _parse_datetime_local(raw.get("slot_creation_end")),
            "booking_start": _parse_datetime_local(raw.get("booking_start")),
            "booking_end": _parse_datetime_local(raw.get("booking_end")),
        }
        exam, error = save_examination(None, data)
        if error:
            flash(error, "danger")
            return (
                render_template(
                    "admin/examination_form.html",
                    exam=None,
                    courses=active_courses,
                    form=raw,
                ),
                400,
            )
        flash(f"Examination '{exam.title}' created in Draft status.", "success")
        return redirect(url_for("admin.examination_detail", exam_id=exam.id))

    preselected_course = _parse_int(request.args.get("course_id"))
    return render_template(
        "admin/examination_form.html",
        exam=None,
        courses=active_courses,
        form={"course_id": str(preselected_course) if preselected_course else ""},
    )


@admin_bp.route("/examinations/<int:exam_id>")
@role_required(ROLE_ADMIN)
def examination_detail(exam_id: int):
    """View examination details, timeline, status transitions, assignments, and rubric."""
    exam = db.get_or_404(Examination, exam_id)
    assignments = exam.examiner_assignments.all()
    assigned_ids = {a.examiner_id for a in assignments}
    eligible_examiners = (
        User.query.filter(
            User.role == ROLE_EXAMINER,
            User.is_approved.is_(True),
            User.is_active.is_(True),
            ~User.id.in_(assigned_ids) if assigned_ids else True,
        )
        .order_by(User.full_name.asc())
        .all()
    )
    allowed_next = ALLOWED_STATUS_TRANSITIONS.get(exam.status, ())
    return render_template(
        "admin/examination_detail.html",
        exam=exam,
        assignments=assignments,
        eligible_examiners=eligible_examiners,
        allowed_next=allowed_next,
    )


@admin_bp.route("/examinations/<int:exam_id>/edit", methods=["GET", "POST"])
@role_required(ROLE_ADMIN)
def edit_examination(exam_id: int):
    """Edit examination details and timeline windows."""
    exam = db.get_or_404(Examination, exam_id)
    all_courses = Course.query.order_by(Course.code.asc()).all()
    if request.method == "POST":
        raw = request.form
        data = {
            "course_id": _parse_int(raw.get("course_id")),
            "title": raw.get("title", ""),
            "exam_type": raw.get("exam_type", ""),
            "description": raw.get("description", ""),
            "duration_minutes": _parse_int(raw.get("duration_minutes")),
            "max_marks": _parse_float(raw.get("max_marks")),
            "slot_creation_start": _parse_datetime_local(raw.get("slot_creation_start")),
            "slot_creation_end": _parse_datetime_local(raw.get("slot_creation_end")),
            "booking_start": _parse_datetime_local(raw.get("booking_start")),
            "booking_end": _parse_datetime_local(raw.get("booking_end")),
        }
        updated, error = save_examination(exam, data)
        if error:
            flash(error, "danger")
            return (
                render_template(
                    "admin/examination_form.html",
                    exam=exam,
                    courses=all_courses,
                    form=raw,
                ),
                400,
            )
        flash(f"Examination '{updated.title}' updated.", "success")
        return redirect(url_for("admin.examination_detail", exam_id=updated.id))

    form = {
        "course_id": str(exam.course_id),
        "title": exam.title,
        "exam_type": exam.exam_type,
        "description": exam.description or "",
        "duration_minutes": str(exam.duration_minutes),
        "max_marks": str(exam.max_marks),
        "slot_creation_start": exam.slot_creation_start.strftime("%Y-%m-%dT%H:%M"),
        "slot_creation_end": exam.slot_creation_end.strftime("%Y-%m-%dT%H:%M"),
        "booking_start": exam.booking_start.strftime("%Y-%m-%dT%H:%M"),
        "booking_end": exam.booking_end.strftime("%Y-%m-%dT%H:%M"),
    }
    return render_template(
        "admin/examination_form.html",
        exam=exam,
        courses=all_courses,
        form=form,
    )


@admin_bp.route("/examinations/<int:exam_id>/status", methods=["POST"])
@role_required(ROLE_ADMIN)
def change_examination_status(exam_id: int):
    """Transition an examination's lifecycle status with timeline and rubric guards."""
    exam = db.get_or_404(Examination, exam_id)
    target_status = request.form.get("status", "").strip()
    error = transition_examination_status(exam, target_status)
    if error:
        flash(error, "danger")
        return redirect(url_for("admin.examination_detail", exam_id=exam.id))
    flash(f"Examination status updated to '{exam.status}'.", "success")
    return redirect(url_for("admin.examination_detail", exam_id=exam.id))


@admin_bp.route("/examinations/<int:exam_id>/delete", methods=["POST"])
@role_required(ROLE_ADMIN)
def remove_examination(exam_id: int):
    """Delete an examination only if no dependent slots, bookings, or evaluations exist."""
    exam = db.get_or_404(Examination, exam_id)
    error = delete_examination(exam)
    if error:
        flash(error, "danger")
        return redirect(url_for("admin.examination_detail", exam_id=exam.id))
    flash(f"Examination '{exam.title}' deleted.", "success")
    return redirect(url_for("admin.examinations"))


# ---------------------------------------------------------------------------
# Examiner Management
# ---------------------------------------------------------------------------


@admin_bp.route("/examiners")
@role_required(ROLE_ADMIN)
def examiners():
    """List, search, and filter registered examiners."""
    search = request.args.get("q", "").strip()
    approval_filter = request.args.get("approval", "all")
    active_filter = request.args.get("active", "all")
    page = _parse_int(request.args.get("page")) or 1

    pagination = query_examiners(
        search=search,
        approval_filter=approval_filter,
        active_filter=active_filter,
        page=page,
    )
    return render_template(
        "admin/examiners.html",
        pagination=pagination,
        examiners=pagination.items,
        search=search,
        approval_filter=approval_filter,
        active_filter=active_filter,
    )


@admin_bp.route("/examiners/<int:user_id>")
@role_required(ROLE_ADMIN)
def examiner_detail(user_id: int):
    """View examiner details and assigned examinations."""
    examiner = db.get_or_404(User, user_id)
    if examiner.role != ROLE_EXAMINER:
        abort(404)
    assignments = examiner.examiner_assignments.order_by(ExaminerAssignment.assigned_at.desc()).all()
    return render_template("admin/examiner_detail.html", examiner=examiner, assignments=assignments)


@admin_bp.route("/examiners/<int:user_id>/approve", methods=["POST"])
@role_required(ROLE_ADMIN)
def approve_examiner_route(user_id: int):
    """Approve a pending examiner account."""
    examiner = db.get_or_404(User, user_id)
    error = approve_examiner(examiner)
    if error:
        flash(error, "danger")
        return redirect(url_for("admin.examiners"))
    flash(f"Examiner '{examiner.full_name}' approved.", "success")
    return redirect(request.referrer or url_for("admin.examiners"))


@admin_bp.route("/examiners/<int:user_id>/reject", methods=["POST"])
@role_required(ROLE_ADMIN)
def reject_examiner_route(user_id: int):
    """Reject a pending examiner registration safely."""
    examiner = db.get_or_404(User, user_id)
    error = reject_examiner(examiner)
    if error:
        flash(error, "danger")
        return redirect(url_for("admin.examiners"))
    flash(f"Examiner registration for '{examiner.full_name}' rejected and deactivated.", "warning")
    return redirect(request.referrer or url_for("admin.examiners"))


@admin_bp.route("/examiners/<int:user_id>/toggle-active", methods=["POST"])
@role_required(ROLE_ADMIN)
def toggle_examiner_route(user_id: int):
    """Activate or deactivate an examiner account."""
    examiner = db.get_or_404(User, user_id)
    new_state, error = toggle_examiner_active(examiner)
    if error:
        flash(error, "danger")
        return redirect(url_for("admin.examiners"))
    state_label = "activated" if new_state else "deactivated"
    flash(f"Examiner '{examiner.full_name}' {state_label}.", "success")
    return redirect(request.referrer or url_for("admin.examiners"))


# ---------------------------------------------------------------------------
# Examiner Assignments
# ---------------------------------------------------------------------------


@admin_bp.route("/assignments")
@role_required(ROLE_ADMIN)
def assignments():
    """Search and filter examiner-to-examination assignments."""
    search = request.args.get("q", "").strip()
    exam_id = _parse_int(request.args.get("exam_id"))
    page = _parse_int(request.args.get("page")) or 1

    pagination = query_assignments(search=search, exam_id=exam_id, page=page)
    exams = Examination.query.order_by(Examination.title.asc()).all()
    return render_template(
        "admin/assignments.html",
        pagination=pagination,
        assignments=pagination.items,
        exams=exams,
        search=search,
        exam_id=exam_id,
    )


@admin_bp.route("/examinations/<int:exam_id>/assign-examiner", methods=["POST"])
@role_required(ROLE_ADMIN)
def assign_examiner(exam_id: int):
    """Assign an approved, active examiner to an examination."""
    exam = db.get_or_404(Examination, exam_id)
    examiner_id = _parse_int(request.form.get("examiner_id"))
    if examiner_id is None:
        flash("Please select an examiner to assign.", "danger")
        return redirect(url_for("admin.examination_detail", exam_id=exam.id))

    error = assign_examiner_to_exam(exam, examiner_id)
    if error:
        flash(error, "danger")
        return redirect(url_for("admin.examination_detail", exam_id=exam.id))

    flash("Examiner assigned to examination.", "success")
    return redirect(url_for("admin.examination_detail", exam_id=exam.id))


@admin_bp.route("/assignments/<int:assignment_id>/remove", methods=["POST"])
@role_required(ROLE_ADMIN)
def remove_assignment(assignment_id: int):
    """Remove an examiner assignment if no dependent slots or evaluations exist."""
    assignment = db.get_or_404(ExaminerAssignment, assignment_id)
    exam_id = assignment.examination_id
    error = remove_examiner_assignment(assignment)
    if error:
        flash(error, "danger")
        return redirect(request.referrer or url_for("admin.examination_detail", exam_id=exam_id))

    flash("Examiner assignment removed.", "success")
    return redirect(request.referrer or url_for("admin.examination_detail", exam_id=exam_id))


# ---------------------------------------------------------------------------
# Rubric Management
# ---------------------------------------------------------------------------


@admin_bp.route("/examinations/<int:exam_id>/rubric")
@role_required(ROLE_ADMIN)
def rubric(exam_id: int):
    """View and manage rubric criteria for an examination."""
    exam = db.get_or_404(Examination, exam_id)
    return render_template("admin/rubric.html", exam=exam, criteria=exam.rubric_criteria)


@admin_bp.route("/examinations/<int:exam_id>/rubric/add", methods=["POST"])
@role_required(ROLE_ADMIN)
def add_rubric(exam_id: int):
    """Add a rubric criterion to an examination."""
    exam = db.get_or_404(Examination, exam_id)
    title = request.form.get("title", "")
    description = request.form.get("description", "")
    max_marks = _parse_float(request.form.get("max_marks"))
    weightage = _parse_float(request.form.get("weightage"))
    if weightage is None:
        weightage = 0.0
    display_order = _parse_int(request.form.get("display_order"))

    criterion, error = add_rubric_criterion(
        exam,
        title=title,
        description=description,
        max_marks=max_marks,
        weightage=weightage,
        display_order=display_order,
    )
    if error:
        flash(error, "danger")
        return redirect(url_for("admin.rubric", exam_id=exam.id))

    flash(f"Rubric criterion '{criterion.title}' added.", "success")
    return redirect(url_for("admin.rubric", exam_id=exam.id))


@admin_bp.route("/rubric/<int:criterion_id>/edit", methods=["GET", "POST"])
@role_required(ROLE_ADMIN)
def edit_rubric(criterion_id: int):
    """Edit an existing rubric criterion."""
    criterion = db.get_or_404(RubricCriterion, criterion_id)
    exam = criterion.examination
    if request.method == "POST":
        title = request.form.get("title", "")
        description = request.form.get("description", "")
        max_marks = _parse_float(request.form.get("max_marks"))
        weightage = _parse_float(request.form.get("weightage"))
        if weightage is None:
            weightage = 0.0
        display_order = _parse_int(request.form.get("display_order"))

        error = update_rubric_criterion(
            criterion,
            title=title,
            description=description,
            max_marks=max_marks,
            weightage=weightage,
            display_order=display_order,
        )
        if error:
            flash(error, "danger")
            return render_template("admin/rubric_edit.html", exam=exam, criterion=criterion), 400

        flash(f"Criterion '{criterion.title}' updated.", "success")
        return redirect(url_for("admin.rubric", exam_id=exam.id))

    return render_template("admin/rubric_edit.html", exam=exam, criterion=criterion)


@admin_bp.route("/rubric/<int:criterion_id>/delete", methods=["POST"])
@role_required(ROLE_ADMIN)
def delete_rubric(criterion_id: int):
    """Remove a rubric criterion when safe."""
    criterion = db.get_or_404(RubricCriterion, criterion_id)
    exam_id = criterion.examination_id
    error = delete_rubric_criterion(criterion)
    if error:
        flash(error, "danger")
        return redirect(url_for("admin.rubric", exam_id=exam_id))

    flash("Rubric criterion deleted.", "success")
    return redirect(url_for("admin.rubric", exam_id=exam_id))


@admin_bp.route("/rubric/<int:criterion_id>/move", methods=["POST"])
@role_required(ROLE_ADMIN)
def move_rubric(criterion_id: int):
    """Move a rubric criterion up or down in display order."""
    criterion = db.get_or_404(RubricCriterion, criterion_id)
    direction = request.form.get("direction", "")
    if direction not in ("up", "down"):
        flash("Invalid move direction.", "danger")
        return redirect(url_for("admin.rubric", exam_id=criterion.examination_id))

    error = move_rubric_criterion(criterion, direction)
    if error:
        flash(error, "danger")
        return redirect(url_for("admin.rubric", exam_id=criterion.examination_id))

    return redirect(url_for("admin.rubric", exam_id=criterion.examination_id))


# ---------------------------------------------------------------------------
# Slot Overview (Read-only for Stage 4)
# ---------------------------------------------------------------------------


@admin_bp.route("/slots")
@role_required(ROLE_ADMIN)
def slots():
    """Read-only Admin overview of all examination slots."""
    exam_id = _parse_int(request.args.get("exam_id"))
    examiner_id = _parse_int(request.args.get("examiner_id"))
    slot_date_str = request.args.get("slot_date", "").strip()
    slot_date = None
    if slot_date_str:
        try:
            slot_date = datetime.strptime(slot_date_str, "%Y-%m-%d").date()
        except ValueError:
            slot_date = None
    status_filter = request.args.get("status", "all")
    page = _parse_int(request.args.get("page")) or 1

    pagination = query_slots(
        examiner_id=examiner_id,
        exam_id=exam_id,
        slot_date=slot_date,
        status_filter=status_filter,
        page=page,
    )
    exams = Examination.query.order_by(Examination.title.asc()).all()
    examiners_list = (
        User.query.filter_by(role=ROLE_EXAMINER, is_approved=True)
        .order_by(User.full_name.asc())
        .all()
    )
    return render_template(
        "admin/slots.html",
        pagination=pagination,
        slots=pagination.items,
        exams=exams,
        examiners=examiners_list,
        slot_statuses=SLOT_STATUSES,
        exam_id=exam_id,
        examiner_id=examiner_id,
        slot_date=slot_date_str,
        status_filter=status_filter,
    )

