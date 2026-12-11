"""User model supporting Admin, Examiner, and Student roles."""

from flask_login import UserMixin
from werkzeug.security import check_password_hash, generate_password_hash

from extensions import db, local_now

ROLE_ADMIN = "admin"
ROLE_EXAMINER = "examiner"
ROLE_STUDENT = "student"
VALID_ROLES = (ROLE_ADMIN, ROLE_EXAMINER, ROLE_STUDENT)


class User(UserMixin, db.Model):
    """Unified user account for Admin, Examiner, and Student roles."""

    __tablename__ = "users"
    __table_args__ = (
        db.CheckConstraint(
            "role IN ('admin', 'examiner', 'student')",
            name="ck_user_valid_role",
        ),
    )

    id = db.Column(db.Integer, primary_key=True)
    user_code = db.Column(db.String(32), unique=True, nullable=False, index=True)
    full_name = db.Column(db.String(120), nullable=False, index=True)
    email = db.Column(db.String(120), unique=True, nullable=False, index=True)
    password_hash = db.Column(db.String(255), nullable=False)
    role = db.Column(db.String(20), nullable=False, index=True)
    department = db.Column(db.String(100), nullable=True)
    phone = db.Column(db.String(20), nullable=True)
    is_approved = db.Column(db.Boolean, nullable=False, default=True)
    is_active = db.Column(db.Boolean, nullable=False, default=True)
    created_at = db.Column(db.DateTime, nullable=False, default=local_now)

    examiner_assignments = db.relationship(
        "ExaminerAssignment",
        back_populates="examiner",
        cascade="all, delete-orphan",
        lazy="dynamic",
    )
    created_slots = db.relationship(
        "ExaminationSlot",
        back_populates="examiner",
        cascade="all, delete-orphan",
        lazy="dynamic",
    )
    bookings = db.relationship(
        "Booking",
        back_populates="student",
        cascade="all, delete-orphan",
        lazy="dynamic",
    )
    evaluations = db.relationship(
        "Evaluation",
        back_populates="examiner",
        lazy="dynamic",
    )

    def set_password(self, password: str) -> None:
        """Hash and store the user's password."""
        self.password_hash = generate_password_hash(password)

    def check_password(self, password: str) -> bool:
        """Verify a plaintext password against the stored hash."""
        return check_password_hash(self.password_hash, password)

    @property
    def is_admin(self) -> bool:
        return self.role == ROLE_ADMIN

    @property
    def is_examiner(self) -> bool:
        return self.role == ROLE_EXAMINER

    @property
    def is_student(self) -> bool:
        return self.role == ROLE_STUDENT

    def __repr__(self) -> str:
        return f"<User {self.user_code} ({self.role})>"
