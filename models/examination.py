"""Examination database model."""

from extensions import db, local_now

STATUS_DRAFT = "Draft"
STATUS_SLOT_CREATION = "Slot Creation"
STATUS_BOOKING_OPEN = "Booking Open"
STATUS_CLOSED = "Closed"
STATUS_COMPLETED = "Completed"

EXAM_STATUSES = (
    STATUS_DRAFT,
    STATUS_SLOT_CREATION,
    STATUS_BOOKING_OPEN,
    STATUS_CLOSED,
    STATUS_COMPLETED,
)


class Examination(db.Model):
    """Examination under a course with scheduling windows and publication state."""

    __tablename__ = "examinations"
    __table_args__ = (
        db.CheckConstraint("duration_minutes > 0", name="ck_exam_duration_pos"),
        db.CheckConstraint("max_marks > 0", name="ck_exam_max_marks_pos"),
        db.CheckConstraint(
            "slot_creation_start < slot_creation_end",
            name="ck_exam_slot_window_order",
        ),
        db.CheckConstraint(
            "slot_creation_end <= booking_start",
            name="ck_exam_slot_before_booking",
        ),
        db.CheckConstraint(
            "booking_start < booking_end",
            name="ck_exam_booking_window_order",
        ),
        db.CheckConstraint(
            "status IN ('Draft', 'Slot Creation', 'Booking Open', 'Closed', 'Completed')",
            name="ck_exam_valid_status",
        ),
    )

    id = db.Column(db.Integer, primary_key=True)
    course_id = db.Column(
        db.Integer,
        db.ForeignKey("courses.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    title = db.Column(db.String(150), nullable=False, index=True)
    exam_type = db.Column(db.String(50), nullable=False)
    description = db.Column(db.Text, nullable=True)
    duration_minutes = db.Column(db.Integer, nullable=False)
    max_marks = db.Column(db.Float, nullable=False)
    slot_creation_start = db.Column(db.DateTime, nullable=False)
    slot_creation_end = db.Column(db.DateTime, nullable=False)
    booking_start = db.Column(db.DateTime, nullable=False)
    booking_end = db.Column(db.DateTime, nullable=False)
    status = db.Column(db.String(20), nullable=False, default=STATUS_DRAFT, index=True)
    results_published = db.Column(db.Boolean, nullable=False, default=False)
    published_at = db.Column(db.DateTime, nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=local_now)

    course = db.relationship("Course", back_populates="examinations")
    examiner_assignments = db.relationship(
        "ExaminerAssignment",
        back_populates="examination",
        cascade="all, delete-orphan",
        lazy="dynamic",
    )
    rubric_criteria = db.relationship(
        "RubricCriterion",
        back_populates="examination",
        cascade="all, delete-orphan",
        order_by="RubricCriterion.display_order, RubricCriterion.id",
    )
    slots = db.relationship(
        "ExaminationSlot",
        back_populates="examination",
        cascade="all, delete-orphan",
        lazy="dynamic",
    )
    bookings = db.relationship(
        "Booking",
        back_populates="examination",
        cascade="all, delete-orphan",
        lazy="dynamic",
    )

    @property
    def rubric_total_marks(self) -> float:
        """Return sum of maximum marks across configured rubric criteria."""
        return round(sum(c.max_marks for c in self.rubric_criteria), 2)

    def is_rubric_consistent(self) -> bool:
        """Verify rubric criteria maximum marks sum to the examination maximum marks."""
        return bool(self.rubric_criteria) and abs(self.rubric_total_marks - self.max_marks) < 1e-6

    def validate_windows(self) -> str | None:
        """Validate logical ordering of slot creation and booking windows."""
        if self.slot_creation_start >= self.slot_creation_end:
            return "Slot creation start must be earlier than slot creation end."
        if self.slot_creation_end > self.booking_start:
            return "Slot creation must close before or at student booking start."
        if self.booking_start >= self.booking_end:
            return "Booking start must be earlier than booking end."
        return None

    def __repr__(self) -> str:
        return f"<Examination {self.id}: {self.title} ({self.status})>"
