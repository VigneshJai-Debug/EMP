"""Examiner assignment database model."""

from extensions import db, local_now


class ExaminerAssignment(db.Model):
    """Associates an approved examiner with an examination."""

    __tablename__ = "examiner_assignments"
    __table_args__ = (
        db.UniqueConstraint("examination_id", "examiner_id", name="uq_exam_examiner"),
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
    assigned_at = db.Column(db.DateTime, nullable=False, default=local_now)

    examination = db.relationship("Examination", back_populates="examiner_assignments")
    examiner = db.relationship("User", back_populates="examiner_assignments")

    def __repr__(self) -> str:
        return f"<ExaminerAssignment exam={self.examination_id} examiner={self.examiner_id}>"
