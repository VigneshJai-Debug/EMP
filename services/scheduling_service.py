"""Examiner scheduling and slot management service layer."""

from datetime import date, time

from sqlalchemy import func, or_
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from extensions import db, local_now
from models import (
    Booking,
    Course,
    Examination,
    ExaminationSlot,
    ExaminerAssignment,
    User,
)
from models.booking import BOOKING_BOOKED, BOOKING_COMPLETED
from models.examination import (
    STATUS_BOOKING_OPEN,
    STATUS_DRAFT,
    STATUS_SLOT_CREATION,
)
from models.slot import (
    SLOT_AVAILABLE,
    SLOT_CANCELLED,
    SLOT_FULL,
)


def get_examiner_assignment(examiner_id: int, exam_id: int) -> ExaminerAssignment | None:
    """Return the assignment linking an examiner to an examination, if present."""
    return ExaminerAssignment.query.filter_by(
        examiner_id=examiner_id,
        examination_id=exam_id,
    ).first()


def can_examiner_create_slots(exam: Examination) -> tuple[bool, str | None]:
    """Check whether an examination currently allows slot creation."""
    if exam.status != STATUS_SLOT_CREATION:
        return False, f"Slot creation is not open (examination status is '{exam.status}')."

    now = local_now()
    if now < exam.slot_creation_start:
        return (
            False,
            f"Slot creation window has not started yet (opens {exam.slot_creation_start.strftime('%Y-%m-%d %H:%M')}).",
        )
    if now > exam.slot_creation_end:
        return (
            False,
            f"Slot creation window closed at {exam.slot_creation_end.strftime('%Y-%m-%d %H:%M')}.",
        )
    if now >= exam.booking_start:
        return False, "Slot creation is closed because student booking has begun."
    if not exam.is_rubric_consistent():
        return (
            False,
            f"Slot creation requires a consistent rubric (current total {exam.rubric_total_marks} vs max {exam.max_marks}).",
        )
    return True, None


def can_examiner_modify_slot(slot: ExaminationSlot) -> tuple[bool, str | None]:
    """Check whether an examiner may edit or cancel an existing slot."""
    active_bookings = (
        Booking.query.filter(
            Booking.slot_id == slot.id,
            Booking.status.in_([BOOKING_BOOKED, BOOKING_COMPLETED]),
        ).count()
    )
    if active_bookings > 0 or slot.available_seats < slot.max_capacity:
        return False, "Cannot modify or cancel a slot that already has active bookings."

    if slot.status == SLOT_CANCELLED:
        return False, "Cancelled slots cannot be modified."

    exam = slot.examination
    if exam.status != STATUS_SLOT_CREATION:
        return False, f"Slots cannot be modified once examination status is '{exam.status}'."

    now = local_now()
    if now >= exam.booking_start or now > exam.slot_creation_end:
        return False, "Slots cannot be modified once slot creation closes or booking begins."

    return True, None


def get_examiner_dashboard_data(examiner: User) -> dict:
    """Compute live dashboard statistics and upcoming items for an examiner."""
    now = local_now()
    today = now.date()
    now_time = now.time()

    assignments = (
        ExaminerAssignment.query.join(Examination)
        .join(Course)
        .filter(ExaminerAssignment.examiner_id == examiner.id)
        .order_by(Examination.booking_start.asc())
        .all()
    )

    assigned_exam_count = len(assignments)
    upcoming_exams_count = sum(
        1
        for a in assignments
        if a.examination.status in (STATUS_DRAFT, STATUS_SLOT_CREATION, STATUS_BOOKING_OPEN)
        and a.examination.booking_end >= now
    )

    non_cancelled_slots = ExaminationSlot.query.filter(
        ExaminationSlot.examiner_id == examiner.id,
        ExaminationSlot.status != SLOT_CANCELLED,
    )
    total_slots = non_cancelled_slots.count()
    full_slots = non_cancelled_slots.filter(ExaminationSlot.status == SLOT_FULL).count()

    seat_totals = (
        db.session.query(
            func.coalesce(func.sum(ExaminationSlot.max_capacity), 0),
            func.coalesce(func.sum(ExaminationSlot.available_seats), 0),
        )
        .filter(
            ExaminationSlot.examiner_id == examiner.id,
            ExaminationSlot.status != SLOT_CANCELLED,
        )
        .first()
    )
    total_capacity = int(seat_totals[0] or 0)
    available_seats = int(seat_totals[1] or 0)
    booked_seats = total_capacity - available_seats

    upcoming_slots_query = (
        ExaminationSlot.query.join(Examination)
        .filter(
            ExaminationSlot.examiner_id == examiner.id,
            ExaminationSlot.status != SLOT_CANCELLED,
            or_(
                ExaminationSlot.slot_date > today,
                (ExaminationSlot.slot_date == today) & (ExaminationSlot.end_time >= now_time),
            ),
        )
        .order_by(ExaminationSlot.slot_date.asc(), ExaminationSlot.start_time.asc())
    )
    upcoming_slots_count = upcoming_slots_query.count()
    upcoming_slots = upcoming_slots_query.limit(5).all()

    return {
        "stats": {
            "assigned_exams": assigned_exam_count,
            "upcoming_exams": upcoming_exams_count,
            "total_slots": total_slots,
            "booked_seats": booked_seats,
            "available_seats": available_seats,
            "full_slots": full_slots,
            "upcoming_slots": upcoming_slots_count,
        },
        "assignments": assignments,
        "upcoming_slots": upcoming_slots,
        "now": now,
    }


def has_overlapping_slot(
    examiner_id: int,
    slot_date: date,
    start_time: time,
    end_time: time,
    exclude_slot_id: int | None = None,
) -> ExaminationSlot | None:
    """Return an overlapping non-cancelled slot for the same examiner across all exams."""
    query = ExaminationSlot.query.filter(
        ExaminationSlot.examiner_id == examiner_id,
        ExaminationSlot.slot_date == slot_date,
        ExaminationSlot.status != SLOT_CANCELLED,
        ExaminationSlot.start_time < end_time,
        ExaminationSlot.end_time > start_time,
    )
    if exclude_slot_id is not None:
        query = query.filter(ExaminationSlot.id != exclude_slot_id)
    return query.first()


def create_slot(
    examiner: User,
    exam: Examination,
    slot_date: date | None,
    start_time: time | None,
    end_time: time | None,
    max_capacity: int | None,
) -> tuple[ExaminationSlot | None, str | None]:
    """Validate and create a new examination slot for an assigned examiner."""
    if not examiner.is_examiner or not examiner.is_approved or not examiner.is_active:
        return None, "Only approved and active examiners can create slots."

    if get_examiner_assignment(examiner.id, exam.id) is None:
        return None, "You are not assigned to this examination."

    allowed, window_err = can_examiner_create_slots(exam)
    if not allowed:
        return None, window_err

    validation_err = _validate_slot_fields(slot_date, start_time, end_time, max_capacity)
    if validation_err:
        return None, validation_err

    conflict = has_overlapping_slot(examiner.id, slot_date, start_time, end_time)
    if conflict is not None:
        return (
            None,
            f"Slot overlaps with your existing slot on {conflict.slot_date.strftime('%Y-%m-%d')} "
            f"({conflict.start_time.strftime('%H:%M')}–{conflict.end_time.strftime('%H:%M')}) "
            f"for '{conflict.examination.title}'.",
        )

    slot = ExaminationSlot(
        examination_id=exam.id,
        examiner_id=examiner.id,
        slot_date=slot_date,
        start_time=start_time,
        end_time=end_time,
        max_capacity=max_capacity,
        available_seats=max_capacity,
        status=SLOT_AVAILABLE,
    )

    try:
        db.session.add(slot)
        db.session.commit()
    except (IntegrityError, SQLAlchemyError):
        db.session.rollback()
        return None, "Could not create slot due to a database constraint."

    return slot, None


def update_slot(
    examiner: User,
    slot: ExaminationSlot,
    slot_date: date | None,
    start_time: time | None,
    end_time: time | None,
    max_capacity: int | None,
) -> str | None:
    """Validate and update an existing examination slot before booking opens."""
    if slot.examiner_id != examiner.id or get_examiner_assignment(examiner.id, slot.examination_id) is None:
        return "You are not authorized to modify this slot."

    allowed, guard_err = can_examiner_modify_slot(slot)
    if not allowed:
        return guard_err

    validation_err = _validate_slot_fields(slot_date, start_time, end_time, max_capacity)
    if validation_err:
        return validation_err

    conflict = has_overlapping_slot(
        examiner.id,
        slot_date,
        start_time,
        end_time,
        exclude_slot_id=slot.id,
    )
    if conflict is not None:
        return (
            f"Slot overlaps with your existing slot on {conflict.slot_date.strftime('%Y-%m-%d')} "
            f"({conflict.start_time.strftime('%H:%M')}–{conflict.end_time.strftime('%H:%M')}) "
            f"for '{conflict.examination.title}'."
        )

    slot.slot_date = slot_date
    slot.start_time = start_time
    slot.end_time = end_time
    slot.max_capacity = max_capacity
    slot.available_seats = max_capacity
    slot.status = SLOT_AVAILABLE

    try:
        db.session.commit()
    except (IntegrityError, SQLAlchemyError):
        db.session.rollback()
        return "Could not update slot due to a database constraint."

    return None


def cancel_slot(examiner: User, slot: ExaminationSlot) -> str | None:
    """Cancel an examiner's slot safely when no active bookings exist."""
    if slot.examiner_id != examiner.id or get_examiner_assignment(examiner.id, slot.examination_id) is None:
        return "You are not authorized to cancel this slot."

    allowed, guard_err = can_examiner_modify_slot(slot)
    if not allowed:
        return guard_err

    slot.status = SLOT_CANCELLED
    try:
        db.session.commit()
    except SQLAlchemyError:
        db.session.rollback()
        return "Could not cancel slot due to a database error."

    return None


def query_slots(
    examiner_id: int | None = None,
    exam_id: int | None = None,
    slot_date: date | None = None,
    status_filter: str = "all",
    page: int = 1,
    per_page: int = 12,
):
    """Query examination slots with SQL-level filters and pagination."""
    query = ExaminationSlot.query.join(Examination).join(User, ExaminationSlot.examiner_id == User.id)
    if examiner_id is not None:
        query = query.filter(ExaminationSlot.examiner_id == examiner_id)
    if exam_id is not None:
        query = query.filter(ExaminationSlot.examination_id == exam_id)
    if slot_date is not None:
        query = query.filter(ExaminationSlot.slot_date == slot_date)
    if status_filter and status_filter != "all":
        query = query.filter(ExaminationSlot.status == status_filter)

    return query.order_by(
        ExaminationSlot.slot_date.asc(),
        ExaminationSlot.start_time.asc(),
        ExaminationSlot.id.asc(),
    ).paginate(page=page, per_page=per_page, error_out=False)


def _validate_slot_fields(
    slot_date: date | None,
    start_time: time | None,
    end_time: time | None,
    max_capacity: int | None,
) -> str | None:
    """Validate slot date, time ordering, and capacity."""
    if slot_date is None or start_time is None or end_time is None:
        return "Slot date, start time, and end time are required."
    if start_time >= end_time:
        return "End time must be later than start time."
    if max_capacity is None or max_capacity <= 0:
        return "Maximum capacity must be a positive integer."
    return None
