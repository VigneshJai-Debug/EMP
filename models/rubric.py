"""Rubric criterion database model."""

from extensions import db, local_now


class RubricCriterion(db.Model):
    """Evaluation criterion belonging to an examination rubric."""

    __tablename__ = "rubric_criteria"
    __table_args__ = (
        db.CheckConstraint("max_marks > 0", name="ck_rubric_max_marks_pos"),
        db.CheckConstraint("weightage >= 0", name="ck_rubric_weightage_nonneg"),
    )

    id = db.Column(db.Integer, primary_key=True)
    examination_id = db.Column(
        db.Integer,
        db.ForeignKey("examinations.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    title = db.Column(db.String(120), nullable=False)
    description = db.Column(db.Text, nullable=True)
    max_marks = db.Column(db.Float, nullable=False)
    weightage = db.Column(db.Float, nullable=False, default=0.0)
    display_order = db.Column(db.Integer, nullable=False, default=1)
    created_at = db.Column(db.DateTime, nullable=False, default=local_now)

    examination = db.relationship("Examination", back_populates="rubric_criteria")
    scores = db.relationship(
        "EvaluationScore",
        back_populates="criterion",
        cascade="all, delete-orphan",
    )

    def __repr__(self) -> str:
        return f"<RubricCriterion {self.title} ({self.max_marks})>"
