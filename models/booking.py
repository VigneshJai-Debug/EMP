"""Booking and booking history database models."""

from sqlalchemy import Index, text

from extensions import db, local_now

BOOKING_BOOKED = "Booked"
BOOKING_CANCELLED = "Cancelled"
BOOKING_COMPLETED = "Completed"
BOOKING_STATUSES = (BOOKING_BOOKED, BOOKING_CANCELLED, BOOKING_COMPLETED)

ACTION_BOOKED = "Booked"
ACTION_CANCELLED = "Cancelled"
ACTION_RESCHEDULED = "Rescheduled"
ACTION_COMPLETED = "Completed"


class Booking(db.Model):
    """Student examination slot booking with active uniqueness per student and exam."""

    __tablename__ = "bookings"
    __table_args__ = (
        db.CheckConstraint(
            "status IN ('Booked', 'Cancelled', 'Completed')",
            name="ck_booking_valid_status",
        ),
        Index(
            "uq_active_student_exam_booking",
            "student_id",
            "examination_id",
            unique=True,
            sqlite_where=text("status IN ('Booked', 'Completed')"),
        ),
    )

    id = db.Column(db.Integer, primary_key=True)
    booking_code = db.Column(db.String(32), unique=True, nullable=False, index=True)
    examination_id = db.Column(
        db.Integer,
        db.ForeignKey("examinations.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    slot_id = db.Column(
        db.Integer,
        db.ForeignKey("examination_slots.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    student_id = db.Column(
        db.Integer,
        db.ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    status = db.Column(db.String(20), nullable=False, default=BOOKING_BOOKED, index=True)
    booked_at = db.Column(db.DateTime, nullable=False, default=local_now)
    cancelled_at = db.Column(db.DateTime, nullable=True)
    updated_at = db.Column(db.DateTime, nullable=False, default=local_now, onupdate=local_now)

    examination = db.relationship("Examination", back_populates="bookings")
    slot = db.relationship("ExaminationSlot", back_populates="bookings")
    student = db.relationship("User", back_populates="bookings")
    history = db.relationship(
        "BookingHistory",
        back_populates="booking",
        cascade="all, delete-orphan",
        order_by="BookingHistory.created_at, BookingHistory.id",
    )
    evaluation = db.relationship(
        "Evaluation",
        back_populates="booking",
        uselist=False,
        cascade="all, delete-orphan",
    )

    def __repr__(self) -> str:
        return f"<Booking {self.booking_code} ({self.status})>"


class BookingHistory(db.Model):
    """Immutable audit trail for booking creation, cancellation, rescheduling, and completion."""

    __tablename__ = "booking_histories"
    __table_args__ = (
        db.CheckConstraint(
            "action IN ('Booked', 'Cancelled', 'Rescheduled', 'Completed')",
            name="ck_booking_history_valid_action",
        ),
    )

    id = db.Column(db.Integer, primary_key=True)
    booking_id = db.Column(
        db.Integer,
        db.ForeignKey("bookings.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    action = db.Column(db.String(20), nullable=False)
    old_slot_id = db.Column(
        db.Integer,
        db.ForeignKey("examination_slots.id", ondelete="SET NULL"),
        nullable=True,
    )
    new_slot_id = db.Column(
        db.Integer,
        db.ForeignKey("examination_slots.id", ondelete="SET NULL"),
        nullable=True,
    )
    actor_id = db.Column(
        db.Integer,
        db.ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )
    notes = db.Column(db.Text, nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=local_now)

    booking = db.relationship("Booking", back_populates="history")
    old_slot = db.relationship("ExaminationSlot", foreign_keys=[old_slot_id])
    new_slot = db.relationship("ExaminationSlot", foreign_keys=[new_slot_id])
    actor = db.relationship("User", foreign_keys=[actor_id])

    def __repr__(self) -> str:
        return f"<BookingHistory booking={self.booking_id} action={self.action}>"
