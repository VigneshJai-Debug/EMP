"""Examination slot database model."""

from extensions import db, local_now

SLOT_AVAILABLE = "Available"
SLOT_FULL = "Full"
SLOT_CANCELLED = "Cancelled"
SLOT_COMPLETED = "Completed"

SLOT_STATUSES = (
    SLOT_AVAILABLE,
    SLOT_FULL,
    SLOT_CANCELLED,
    SLOT_COMPLETED,
)


class ExaminationSlot(db.Model):
    """Dated and timed examination appointment created by an assigned examiner."""

    __tablename__ = "examination_slots"
    __table_args__ = (
        db.CheckConstraint("max_capacity > 0", name="ck_slot_max_capacity_pos"),
        db.CheckConstraint("available_seats >= 0", name="ck_slot_available_nonneg"),
        db.CheckConstraint("available_seats <= max_capacity", name="ck_slot_available_le_max"),
        db.CheckConstraint("start_time < end_time", name="ck_slot_time_order"),
        db.CheckConstraint(
            "status IN ('Available', 'Full', 'Cancelled', 'Completed')",
            name="ck_slot_valid_status",
        ),
    )

    id = db.Column(db.Integer, primary_key=True)
    examination_id = db.Column(
        db.Integer,
        db.ForeignKey("examinations.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    examiner_id = db.Column(
        db.Integer,
        db.ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    slot_date = db.Column(db.Date, nullable=False, index=True)
    start_time = db.Column(db.Time, nullable=False)
    end_time = db.Column(db.Time, nullable=False)
    max_capacity = db.Column(db.Integer, nullable=False)
    available_seats = db.Column(db.Integer, nullable=False)
    status = db.Column(db.String(20), nullable=False, default=SLOT_AVAILABLE, index=True)
    created_at = db.Column(db.DateTime, nullable=False, default=local_now)

    examination = db.relationship("Examination", back_populates="slots")
    examiner = db.relationship("User", back_populates="created_slots")
    bookings = db.relationship(
        "Booking",
        back_populates="slot",
        lazy="dynamic",
    )

    @property
    def booked_count(self) -> int:
        return self.max_capacity - self.available_seats

    def __repr__(self) -> str:
        return f"<ExaminationSlot {self.id} {self.slot_date} {self.start_time}-{self.end_time} ({self.status})>"
