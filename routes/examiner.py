"""Examiner routes blueprint."""

from datetime import date, datetime, time

from flask import Blueprint, abort, flash, redirect, render_template, request, url_for
from flask_login import current_user

from extensions import db
from models import Course, Examination, ExaminationSlot, ExaminerAssignment
from models.slot import SLOT_STATUSES
from routes.decorators import approved_examiner_required
from services.scheduling_service import (
    can_examiner_create_slots,
    can_examiner_modify_slot,
    cancel_slot,
    create_slot,
    get_examiner_assignment,
    get_examiner_dashboard_data,
    query_slots,
    update_slot,
)

examiner_bp = Blueprint("examiner", __name__, url_prefix="/examiner")


def _parse_int(value: str | None) -> int | None:
    try:
        return int(value) if value not in (None, "") else None
    except ValueError:
        return None


def _parse_date(value: str | None) -> date | None:
    if not value:
        return None
    try:
        return datetime.strptime(value.strip(), "%Y-%m-%d").date()
    except ValueError:
        return None


def _parse_time(value: str | None) -> time | None:
    if not value:
        return None
    for fmt in ("%H:%M", "%H:%M:%S"):
        try:
            return datetime.strptime(value.strip(), fmt).time()
        except ValueError:
            continue
    return None


def _require_assigned_exam(exam_id: int) -> Examination:
    """Fetch examination and enforce that the current examiner is assigned to it."""
    exam = db.get_or_404(Examination, exam_id)
    if get_examiner_assignment(current_user.id, exam.id) is None:
        abort(403, description="You are not assigned to this examination.")
    return exam


def _require_owned_slot(slot_id: int) -> ExaminationSlot:
    """Fetch slot and enforce ownership and examination assignment."""
    slot = db.get_or_404(ExaminationSlot, slot_id)
    if slot.examiner_id != current_user.id or get_examiner_assignment(current_user.id, slot.examination_id) is None:
        abort(403, description="You are not authorized to access this slot.")
    return slot


@examiner_bp.route("/dashboard")
@approved_examiner_required
def dashboard():
    """Approved examiner dashboard with live stats, assigned exams, and upcoming slots."""
    data = get_examiner_dashboard_data(current_user)
    exam_states = {}
    for a in data["assignments"]:
        allowed, reason = can_examiner_create_slots(a.examination)
        exam_states[a.examination_id] = {"allowed": allowed, "reason": reason}

    return render_template(
        "examiner/dashboard.html",
        stats=data["stats"],
        assignments=data["assignments"],
        upcoming_slots=data["upcoming_slots"],
        exam_states=exam_states,
    )


@examiner_bp.route("/examinations")
@approved_examiner_required
def examinations():
    """List examinations assigned to the logged-in examiner."""
    assignments = (
        ExaminerAssignment.query.join(Examination)
        .join(Course)
        .filter(ExaminerAssignment.examiner_id == current_user.id)
        .order_by(Examination.booking_start.asc())
        .all()
    )
    exam_states = {}
    for a in assignments:
        allowed, reason = can_examiner_create_slots(a.examination)
        slot_count = ExaminationSlot.query.filter_by(
            examination_id=a.examination_id,
            examiner_id=current_user.id,
        ).count()
        exam_states[a.examination_id] = {
            "allowed": allowed,
            "reason": reason,
            "slot_count": slot_count,
        }

    return render_template(
        "examiner/examinations.html",
        assignments=assignments,
        exam_states=exam_states,
    )


@examiner_bp.route("/examinations/<int:exam_id>")
@approved_examiner_required
def examination_detail(exam_id: int):
    """View assigned examination details, rubric, and examiner's own slots."""
    exam = _require_assigned_exam(exam_id)
    can_create, window_reason = can_examiner_create_slots(exam)
    slots = (
        ExaminationSlot.query.filter_by(
            examination_id=exam.id,
            examiner_id=current_user.id,
        )
        .order_by(ExaminationSlot.slot_date.asc(), ExaminationSlot.start_time.asc())
        .all()
    )
    return render_template(
        "examiner/examination_detail.html",
        exam=exam,
        slots=slots,
        can_create=can_create,
        window_reason=window_reason,
    )


@examiner_bp.route("/examinations/<int:exam_id>/slots/new", methods=["GET", "POST"])
@approved_examiner_required
def new_slot(exam_id: int):
    """Create a new examination slot for an assigned examination."""
    exam = _require_assigned_exam(exam_id)
    can_create, window_reason = can_examiner_create_slots(exam)

    if request.method == "POST":
        slot_date = _parse_date(request.form.get("slot_date"))
        start_time = _parse_time(request.form.get("start_time"))
        end_time = _parse_time(request.form.get("end_time"))
        max_capacity = _parse_int(request.form.get("max_capacity"))

        slot, error = create_slot(
            examiner=current_user,
            exam=exam,
            slot_date=slot_date,
            start_time=start_time,
            end_time=end_time,
            max_capacity=max_capacity,
        )
        if error:
            flash(error, "danger")
            return (
                render_template(
                    "examiner/slot_form.html",
                    exam=exam,
                    slot=None,
                    can_create=can_create,
                    window_reason=window_reason,
                    form=request.form,
                ),
                400,
            )

        flash("Examination slot created successfully.", "success")
        return redirect(url_for("examiner.examination_detail", exam_id=exam.id))

    if not can_create:
        flash(window_reason, "warning")

    return render_template(
        "examiner/slot_form.html",
        exam=exam,
        slot=None,
        can_create=can_create,
        window_reason=window_reason,
        form={"max_capacity": "1"},
    )


@examiner_bp.route("/slots")
@approved_examiner_required
def slots():
    """List and filter all slots created by the logged-in examiner."""
    exam_id = _parse_int(request.args.get("exam_id"))
    slot_date_str = request.args.get("slot_date", "").strip()
    slot_date = _parse_date(slot_date_str)
    status_filter = request.args.get("status", "all")
    page = _parse_int(request.args.get("page")) or 1

    pagination = query_slots(
        examiner_id=current_user.id,
        exam_id=exam_id,
        slot_date=slot_date,
        status_filter=status_filter,
        page=page,
    )
    assigned_exams = (
        Examination.query.join(ExaminerAssignment)
        .filter(ExaminerAssignment.examiner_id == current_user.id)
        .order_by(Examination.title.asc())
        .all()
    )
    return render_template(
        "examiner/slots.html",
        pagination=pagination,
        slots=pagination.items,
        assigned_exams=assigned_exams,
        slot_statuses=SLOT_STATUSES,
        exam_id=exam_id,
        slot_date=slot_date_str,
        status_filter=status_filter,
    )


@examiner_bp.route("/slots/<int:slot_id>")
@approved_examiner_required
def slot_detail(slot_id: int):
    """View details for an examiner's slot."""
    slot = _require_owned_slot(slot_id)
    can_modify, modify_reason = can_examiner_modify_slot(slot)
    return render_template(
        "examiner/slot_detail.html",
        slot=slot,
        exam=slot.examination,
        can_modify=can_modify,
        modify_reason=modify_reason,
    )


@examiner_bp.route("/slots/<int:slot_id>/edit", methods=["GET", "POST"])
@approved_examiner_required
def edit_slot(slot_id: int):
    """Edit an existing slot before student booking opens."""
    slot = _require_owned_slot(slot_id)
    exam = slot.examination
    can_modify, modify_reason = can_examiner_modify_slot(slot)

    if request.method == "POST":
        slot_date = _parse_date(request.form.get("slot_date"))
        start_time = _parse_time(request.form.get("start_time"))
        end_time = _parse_time(request.form.get("end_time"))
        max_capacity = _parse_int(request.form.get("max_capacity"))

        error = update_slot(
            examiner=current_user,
            slot=slot,
            slot_date=slot_date,
            start_time=start_time,
            end_time=end_time,
            max_capacity=max_capacity,
        )
        if error:
            flash(error, "danger")
            return (
                render_template(
                    "examiner/slot_form.html",
                    exam=exam,
                    slot=slot,
                    can_create=can_modify,
                    window_reason=modify_reason,
                    form=request.form,
                ),
                400,
            )

        flash("Slot updated successfully.", "success")
        return redirect(url_for("examiner.slot_detail", slot_id=slot.id))

    if not can_modify:
        flash(modify_reason, "warning")

    form = {
        "slot_date": slot.slot_date.strftime("%Y-%m-%d"),
        "start_time": slot.start_time.strftime("%H:%M"),
        "end_time": slot.end_time.strftime("%H:%M"),
        "max_capacity": str(slot.max_capacity),
    }
    return render_template(
        "examiner/slot_form.html",
        exam=exam,
        slot=slot,
        can_create=can_modify,
        window_reason=modify_reason,
        form=form,
    )


@examiner_bp.route("/slots/<int:slot_id>/cancel", methods=["POST"])
@approved_examiner_required
def cancel_slot_route(slot_id: int):
    """Cancel a slot safely when no active bookings exist."""
    slot = _require_owned_slot(slot_id)
    error = cancel_slot(current_user, slot)
    if error:
        flash(error, "danger")
        return redirect(url_for("examiner.slot_detail", slot_id=slot.id))

    flash("Slot cancelled successfully.", "success")
    return redirect(url_for("examiner.slots"))
