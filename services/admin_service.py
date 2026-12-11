"""Admin core management service layer."""

from sqlalchemy import func, or_
from sqlalchemy.exc import IntegrityError

from extensions import db, local_now
from models import (
    Booking,
    Course,
    Evaluation,
    Examination,
    ExaminationSlot,
    ExaminerAssignment,
    RubricCriterion,
    User,
)
from models.booking import BOOKING_BOOKED, BOOKING_COMPLETED
from models.evaluation import EVAL_DRAFT, EVAL_PUBLISHED, EVAL_SUBMITTED
from models.examination import (
    STATUS_BOOKING_OPEN,
    STATUS_CLOSED,
    STATUS_COMPLETED,
    STATUS_DRAFT,
    STATUS_SLOT_CREATION,
)
from models.user import ROLE_EXAMINER, ROLE_STUDENT

ALLOWED_STATUS_TRANSITIONS = {
    STATUS_DRAFT: (STATUS_SLOT_CREATION,),
    STATUS_SLOT_CREATION: (STATUS_BOOKING_OPEN,),
    STATUS_BOOKING_OPEN: (STATUS_CLOSED,),
    STATUS_CLOSED: (STATUS_COMPLETED,),
    STATUS_COMPLETED: (),
}


def get_dashboard_stats() -> dict:
    """Compute live administrative statistics from the database."""
    now = local_now()

    total_students = User.query.filter_by(role=ROLE_STUDENT).count()
    total_examiners = User.query.filter_by(role=ROLE_EXAMINER).count()
    pending_examiners = User.query.filter_by(
        role=ROLE_EXAMINER,
        is_approved=False,
        is_active=True,
    ).count()
    approved_active_examiners = User.query.filter_by(
        role=ROLE_EXAMINER,
        is_approved=True,
        is_active=True,
    ).count()

    total_active_courses = Course.query.filter_by(is_active=True).count()
    total_examinations = Examination.query.count()
    upcoming_examinations = Examination.query.filter(
        Examination.status.in_([STATUS_DRAFT, STATUS_SLOT_CREATION, STATUS_BOOKING_OPEN]),
        Examination.booking_end >= now,
    ).count()
    booking_open_examinations = Examination.query.filter(
        Examination.status == STATUS_BOOKING_OPEN,
        Examination.booking_start <= now,
        Examination.booking_end >= now,
    ).count()
    published_examinations = Examination.query.filter_by(results_published=True).count()

    total_bookings = Booking.query.count()
    pending_evaluations = (
        Booking.query.outerjoin(Evaluation)
        .filter(
            Booking.status.in_([BOOKING_BOOKED, BOOKING_COMPLETED]),
            or_(Evaluation.id.is_(None), Evaluation.status == EVAL_DRAFT),
        )
        .count()
    )

    return {
        "total_students": total_students,
        "total_examiners": total_examiners,
        "pending_examiners": pending_examiners,
        "approved_active_examiners": approved_active_examiners,
        "total_active_courses": total_active_courses,
        "total_examinations": total_examinations,
        "upcoming_examinations": upcoming_examinations,
        "booking_open_examinations": booking_open_examinations,
        "total_bookings": total_bookings,
        "pending_evaluations": pending_evaluations,
        "published_examinations": published_examinations,
    }


# ---------------------------------------------------------------------------
# Course Management
# ---------------------------------------------------------------------------


def query_courses(search: str = "", status_filter: str = "all", page: int = 1, per_page: int = 10):
    """Query courses with SQL-level search, status filter, and pagination."""
    query = Course.query
    if search:
        pattern = f"%{search}%"
        query = query.filter(or_(Course.code.ilike(pattern), Course.name.ilike(pattern)))
    if status_filter == "active":
        query = query.filter(Course.is_active.is_(True))
    elif status_filter == "inactive":
        query = query.filter(Course.is_active.is_(False))
    return query.order_by(Course.code.asc()).paginate(page=page, per_page=per_page, error_out=False)


def save_course(course: Course | None, code: str, name: str, description: str, is_active: bool):
    """Validate and create or update a Course record."""
    clean_code = code.strip().upper()
    clean_name = name.strip()
    clean_desc = description.strip() or None

    if not clean_code or len(clean_code) > 20:
        return None, "Course code is required and must be at most 20 characters."
    if not clean_name or len(clean_name) > 150:
        return None, "Course name is required and must be at most 150 characters."

    existing = Course.query.filter(func.upper(Course.code) == clean_code).first()
    if existing and (course is None or existing.id != course.id):
        return None, f"Course code '{clean_code}' already exists."

    if course is None:
        course = Course(
            code=clean_code,
            name=clean_name,
            description=clean_desc,
            is_active=is_active,
        )
        db.session.add(course)
    else:
        course.code = clean_code
        course.name = clean_name
        course.description = clean_desc
        course.is_active = is_active

    try:
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        return None, f"Course code '{clean_code}' already exists."

    return course, None


def toggle_course_active(course: Course) -> bool:
    """Toggle a course's active state and return the new state."""
    course.is_active = not course.is_active
    db.session.commit()
    return course.is_active


def delete_course(course: Course) -> str | None:
    """Delete a course only if it has no associated examinations."""
    if course.examinations.count() > 0:
        return "Cannot delete a course that has associated examinations. Deactivate it instead."
    db.session.delete(course)
    db.session.commit()
    return None


# ---------------------------------------------------------------------------
# Examination Management
# ---------------------------------------------------------------------------


def query_examinations(
    search: str = "",
    status_filter: str = "all",
    course_id: int | None = None,
    page: int = 1,
    per_page: int = 10,
):
    """Query examinations with SQL-level search, filters, and pagination."""
    query = Examination.query.join(Course)
    if search:
        pattern = f"%{search}%"
        query = query.filter(
            or_(
                Examination.title.ilike(pattern),
                Examination.exam_type.ilike(pattern),
                Course.code.ilike(pattern),
                Course.name.ilike(pattern),
            )
        )
    if status_filter and status_filter != "all":
        query = query.filter(Examination.status == status_filter)
    if course_id:
        query = query.filter(Examination.course_id == course_id)
    return query.order_by(Examination.created_at.desc(), Examination.id.desc()).paginate(
        page=page, per_page=per_page, error_out=False
    )


def save_examination(exam: Examination | None, data: dict):
    """Validate and create or update an Examination record with lifecycle safeguards."""
    course = db.session.get(Course, data.get("course_id"))
    if course is None:
        return None, "Please select a valid course."
    if exam is None and not course.is_active:
        return None, "Cannot create an examination under an inactive course."

    title = (data.get("title") or "").strip()
    exam_type = (data.get("exam_type") or "").strip()
    description = (data.get("description") or "").strip() or None
    duration = data.get("duration_minutes")
    max_marks = data.get("max_marks")
    slot_start = data.get("slot_creation_start")
    slot_end = data.get("slot_creation_end")
    book_start = data.get("booking_start")
    book_end = data.get("booking_end")

    if not title or len(title) > 150:
        return None, "Examination title is required and must be at most 150 characters."
    if not exam_type or len(exam_type) > 50:
        return None, "Examination type is required and must be at most 50 characters."
    if duration is None or duration <= 0:
        return None, "Duration must be a positive number of minutes."
    if max_marks is None or max_marks <= 0:
        return None, "Maximum marks must be greater than zero."
    if not all([slot_start, slot_end, book_start, book_end]):
        return None, "All slot creation and booking timeline dates are required."

    if slot_start >= slot_end:
        return None, "Slot creation start must be earlier than slot creation end."
    if slot_end > book_start:
        return None, "Slot creation must close before or at student booking start."
    if book_start >= book_end:
        return None, "Booking start must be earlier than booking end."

    if exam is not None:
        has_bookings = exam.bookings.count() > 0
        has_slots = exam.slots.count() > 0
        has_evals = (
            Evaluation.query.join(Booking)
            .filter(Booking.examination_id == exam.id)
            .count()
            > 0
        )

        if has_evals and abs(exam.max_marks - max_marks) > 1e-6:
            return None, "Cannot change maximum marks after evaluations have been created."
        if exam.status in (STATUS_BOOKING_OPEN, STATUS_CLOSED, STATUS_COMPLETED) and abs(exam.max_marks - max_marks) > 1e-6:
            return None, "Cannot change maximum marks once booking has opened."
        if has_bookings and exam.course_id != course.id:
            return None, "Cannot change course after student bookings exist."
        if (has_slots or has_bookings) and exam.status in (STATUS_CLOSED, STATUS_COMPLETED):
            return None, "Closed or completed examinations with existing activity cannot have their configuration altered."

    if exam is None:
        exam = Examination(
            course_id=course.id,
            title=title,
            exam_type=exam_type,
            description=description,
            duration_minutes=duration,
            max_marks=max_marks,
            slot_creation_start=slot_start,
            slot_creation_end=slot_end,
            booking_start=book_start,
            booking_end=book_end,
            status=STATUS_DRAFT,
        )
        db.session.add(exam)
    else:
        exam.course_id = course.id
        exam.title = title
        exam.exam_type = exam_type
        exam.description = description
        exam.duration_minutes = duration
        exam.max_marks = max_marks
        exam.slot_creation_start = slot_start
        exam.slot_creation_end = slot_end
        exam.booking_start = book_start
        exam.booking_end = book_end

    try:
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        return None, "Examination data violates database constraints."

    return exam, None


def transition_examination_status(exam: Examination, target_status: str) -> str | None:
    """Enforce lifecycle order, timeline windows, and rubric consistency on status changes."""
    allowed = ALLOWED_STATUS_TRANSITIONS.get(exam.status, ())
    if target_status not in allowed:
        return f"Invalid status transition from '{exam.status}' to '{target_status}'."

    window_err = exam.validate_windows()
    if window_err:
        return window_err

    now = local_now()

    if target_status == STATUS_SLOT_CREATION:
        if now < exam.slot_creation_start:
            return (
                f"Cannot open Slot Creation before the configured start time "
                f"({exam.slot_creation_start.strftime('%Y-%m-%d %H:%M')})."
            )
        if now > exam.slot_creation_end:
            return (
                f"Cannot open Slot Creation because the configured window ended at "
                f"{exam.slot_creation_end.strftime('%Y-%m-%d %H:%M')}."
            )

    elif target_status == STATUS_BOOKING_OPEN:
        if not exam.is_rubric_consistent():
            return (
                f"Cannot open Booking: rubric criteria total ({exam.rubric_total_marks}) "
                f"must equal examination maximum marks ({exam.max_marks})."
            )
        if now < exam.booking_start:
            return (
                f"Cannot open Booking before the configured booking start time "
                f"({exam.booking_start.strftime('%Y-%m-%d %H:%M')})."
            )
        if now > exam.booking_end:
            return (
                f"Cannot open Booking because the configured booking window ended at "
                f"{exam.booking_end.strftime('%Y-%m-%d %H:%M')}."
            )

    exam.status = target_status
    db.session.commit()
    return None


def delete_examination(exam: Examination) -> str | None:
    """Delete an examination only if no slots, bookings, or evaluations exist."""
    if exam.slots.count() > 0 or exam.bookings.count() > 0:
        return "Cannot delete an examination that already has slots or bookings."
    eval_count = Evaluation.query.join(Booking).filter(Booking.examination_id == exam.id).count()
    if eval_count > 0:
        return "Cannot delete an examination that has evaluations."
    db.session.delete(exam)
    db.session.commit()
    return None


# ---------------------------------------------------------------------------
# Examiner Management & Assignments
# ---------------------------------------------------------------------------


def query_examiners(
    search: str = "",
    approval_filter: str = "all",
    active_filter: str = "all",
    page: int = 1,
    per_page: int = 10,
):
    """Query examiners with SQL-level search, approval/active filters, and pagination."""
    query = User.query.filter(User.role == ROLE_EXAMINER)
    if search:
        pattern = f"%{search}%"
        query = query.filter(
            or_(
                User.full_name.ilike(pattern),
                User.email.ilike(pattern),
                User.user_code.ilike(pattern),
            )
        )
    if approval_filter == "pending":
        query = query.filter(User.is_approved.is_(False), User.is_active.is_(True))
    elif approval_filter == "approved":
        query = query.filter(User.is_approved.is_(True))

    if active_filter == "active":
        query = query.filter(User.is_active.is_(True))
    elif active_filter == "inactive":
        query = query.filter(User.is_active.is_(False))

    return query.order_by(User.is_approved.asc(), User.created_at.desc()).paginate(
        page=page, per_page=per_page, error_out=False
    )


def approve_examiner(examiner: User) -> str | None:
    """Approve a pending examiner account."""
    if examiner.role != ROLE_EXAMINER:
        return "Target account is not an examiner."
    examiner.is_approved = True
    examiner.is_active = True
    db.session.commit()
    return None


def reject_examiner(examiner: User) -> str | None:
    """Reject a pending examiner safely by deactivating while preserving DB integrity."""
    if examiner.role != ROLE_EXAMINER:
        return "Target account is not an examiner."
    if examiner.is_approved:
        return "Approved examiners cannot be rejected; deactivate the account instead."
    examiner.is_approved = False
    examiner.is_active = False
    db.session.commit()
    return None


def toggle_examiner_active(examiner: User) -> tuple[bool | None, str | None]:
    """Activate or deactivate an examiner account."""
    if examiner.role != ROLE_EXAMINER:
        return None, "Target account is not an examiner."
    examiner.is_active = not examiner.is_active
    db.session.commit()
    return examiner.is_active, None


def query_assignments(
    search: str = "",
    exam_id: int | None = None,
    page: int = 1,
    per_page: int = 10,
):
    """Query examiner assignments with SQL-level search, exam filter, and pagination."""
    query = (
        ExaminerAssignment.query.join(Examination)
        .join(Course)
        .join(User, ExaminerAssignment.examiner_id == User.id)
    )
    if search:
        pattern = f"%{search}%"
        query = query.filter(
            or_(
                Examination.title.ilike(pattern),
                Course.code.ilike(pattern),
                User.full_name.ilike(pattern),
                User.user_code.ilike(pattern),
                User.email.ilike(pattern),
            )
        )
    if exam_id:
        query = query.filter(ExaminerAssignment.examination_id == exam_id)
    return query.order_by(ExaminerAssignment.assigned_at.desc()).paginate(
        page=page, per_page=per_page, error_out=False
    )


def assign_examiner_to_exam(exam: Examination, examiner_id: int) -> str | None:
    """Assign an approved, active examiner to an examination."""
    examiner = db.session.get(User, examiner_id)
    if examiner is None or examiner.role != ROLE_EXAMINER:
        return "Selected user is not a valid examiner."
    if not examiner.is_approved or not examiner.is_active:
        return "Only approved and active examiners can be assigned to an examination."
    if exam.status == STATUS_COMPLETED:
        return "Cannot assign examiners to a completed examination."

    existing = ExaminerAssignment.query.filter_by(
        examination_id=exam.id,
        examiner_id=examiner.id,
    ).first()
    if existing:
        return f"{examiner.full_name} is already assigned to this examination."

    assignment = ExaminerAssignment(examination_id=exam.id, examiner_id=examiner.id)
    db.session.add(assignment)
    try:
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        return f"{examiner.full_name} is already assigned to this examination."
    return None


def remove_examiner_assignment(assignment: ExaminerAssignment) -> str | None:
    """Remove an examiner assignment if no slots or evaluations depend on it."""
    has_slots = (
        ExaminationSlot.query.filter_by(
            examination_id=assignment.examination_id,
            examiner_id=assignment.examiner_id,
        ).count()
        > 0
    )
    if has_slots:
        return "Cannot remove assignment because this examiner has already created slots for the examination."

    has_evals = (
        Evaluation.query.join(Booking)
        .filter(
            Booking.examination_id == assignment.examination_id,
            Evaluation.examiner_id == assignment.examiner_id,
        )
        .count()
        > 0
    )
    if has_evals:
        return "Cannot remove assignment because this examiner has evaluations for the examination."

    db.session.delete(assignment)
    db.session.commit()
    return None


# ---------------------------------------------------------------------------
# Rubric Management
# ---------------------------------------------------------------------------


def _check_rubric_editable(exam: Examination) -> str | None:
    """Prevent rubric structural changes once booking opens or evaluations exist."""
    if exam.status in (STATUS_BOOKING_OPEN, STATUS_CLOSED, STATUS_COMPLETED):
        return f"Rubric cannot be modified while examination status is '{exam.status}'."
    has_evals = (
        Evaluation.query.join(Booking)
        .filter(
            Booking.examination_id == exam.id,
            Evaluation.status.in_([EVAL_SUBMITTED, EVAL_PUBLISHED]),
        )
        .count()
        > 0
    )
    if has_evals:
        return "Rubric cannot be modified after evaluations have been submitted or published."
    return None


def add_rubric_criterion(
    exam: Examination,
    title: str,
    description: str,
    max_marks: float | None,
    weightage: float | None,
    display_order: int | None,
):
    """Validate and add a rubric criterion to an examination."""
    guard_err = _check_rubric_editable(exam)
    if guard_err:
        return None, guard_err

    clean_title = title.strip()
    clean_desc = description.strip() or None
    if not clean_title or len(clean_title) > 120:
        return None, "Criterion title is required and must be at most 120 characters."
    if max_marks is None or max_marks <= 0:
        return None, "Criterion maximum marks must be greater than zero."
    if weightage is None or weightage < 0:
        return None, "Weightage must be zero or positive."

    if display_order is None or display_order <= 0:
        max_order = (
            db.session.query(func.coalesce(func.max(RubricCriterion.display_order), 0))
            .filter(RubricCriterion.examination_id == exam.id)
            .scalar()
        )
        display_order = int(max_order) + 1

    criterion = RubricCriterion(
        examination_id=exam.id,
        title=clean_title,
        description=clean_desc,
        max_marks=round(max_marks, 2),
        weightage=round(weightage, 2),
        display_order=display_order,
    )
    db.session.add(criterion)
    db.session.commit()
    return criterion, None


def update_rubric_criterion(
    criterion: RubricCriterion,
    title: str,
    description: str,
    max_marks: float | None,
    weightage: float | None,
    display_order: int | None,
):
    """Validate and update an existing rubric criterion."""
    guard_err = _check_rubric_editable(criterion.examination)
    if guard_err:
        return guard_err

    clean_title = title.strip()
    clean_desc = description.strip() or None
    if not clean_title or len(clean_title) > 120:
        return "Criterion title is required and must be at most 120 characters."
    if max_marks is None or max_marks <= 0:
        return "Criterion maximum marks must be greater than zero."
    if weightage is None or weightage < 0:
        return "Weightage must be zero or positive."
    if display_order is None or display_order <= 0:
        return "Display order must be a positive integer."

    criterion.title = clean_title
    criterion.description = clean_desc
    criterion.max_marks = round(max_marks, 2)
    criterion.weightage = round(weightage, 2)
    criterion.display_order = display_order
    db.session.commit()
    return None


def delete_rubric_criterion(criterion: RubricCriterion) -> str | None:
    """Remove a rubric criterion when safe."""
    guard_err = _check_rubric_editable(criterion.examination)
    if guard_err:
        return guard_err
    if len(criterion.scores) > 0:
        return "Cannot delete a rubric criterion that already has recorded evaluation scores."
    db.session.delete(criterion)
    db.session.commit()
    return None


def move_rubric_criterion(criterion: RubricCriterion, direction: str) -> str | None:
    """Move a rubric criterion up or down in display order."""
    guard_err = _check_rubric_editable(criterion.examination)
    if guard_err:
        return guard_err

    criteria = (
        RubricCriterion.query.filter_by(examination_id=criterion.examination_id)
        .order_by(RubricCriterion.display_order.asc(), RubricCriterion.id.asc())
        .all()
    )
    # Normalize contiguous display orders before swapping
    for idx, item in enumerate(criteria, start=1):
        item.display_order = idx

    ids = [item.id for item in criteria]
    pos = ids.index(criterion.id)
    if direction == "up" and pos > 0:
        criteria[pos].display_order, criteria[pos - 1].display_order = (
            criteria[pos - 1].display_order,
            criteria[pos].display_order,
        )
    elif direction == "down" and pos < len(criteria) - 1:
        criteria[pos].display_order, criteria[pos + 1].display_order = (
            criteria[pos + 1].display_order,
            criteria[pos].display_order,
        )
    db.session.commit()
    return None
