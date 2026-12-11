"""Evaluation and criterion-wise score database models."""

from extensions import db, local_now

EVAL_DRAFT = "Draft"
EVAL_SUBMITTED = "Submitted"
EVAL_PUBLISHED = "Published"
EVAL_STATUSES = (EVAL_DRAFT, EVAL_SUBMITTED, EVAL_PUBLISHED)


class Evaluation(db.Model):
    """Examiner evaluation record for a single student booking."""

    __tablename__ = "evaluations"
    __table_args__ = (
        db.CheckConstraint("total_marks >= 0", name="ck_evaluation_total_nonneg"),
        db.CheckConstraint(
            "status IN ('Draft', 'Submitted', 'Published')",
            name="ck_evaluation_valid_status",
        ),
    )

    id = db.Column(db.Integer, primary_key=True)
    booking_id = db.Column(
        db.Integer,
        db.ForeignKey("bookings.id", ondelete="CASCADE"),
        unique=True,
        nullable=False,
    )
    examiner_id = db.Column(
        db.Integer,
        db.ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    total_marks = db.Column(db.Float, nullable=False, default=0.0)
    remarks = db.Column(db.Text, nullable=True)
    status = db.Column(db.String(20), nullable=False, default=EVAL_DRAFT, index=True)
    evaluated_at = db.Column(db.DateTime, nullable=False, default=local_now)
    updated_at = db.Column(db.DateTime, nullable=False, default=local_now, onupdate=local_now)

    booking = db.relationship("Booking", back_populates="evaluation")
    examiner = db.relationship("User", back_populates="evaluations")
    scores = db.relationship(
        "EvaluationScore",
        back_populates="evaluation",
        cascade="all, delete-orphan",
    )

    def __repr__(self) -> str:
        return f"<Evaluation booking={self.booking_id} total={self.total_marks} ({self.status})>"


class EvaluationScore(db.Model):
    """Criterion-wise marks awarded within an evaluation."""

    __tablename__ = "evaluation_scores"
    __table_args__ = (
        db.UniqueConstraint("evaluation_id", "criterion_id", name="uq_eval_criterion"),
        db.CheckConstraint("marks_awarded >= 0", name="ck_score_nonneg"),
    )

    id = db.Column(db.Integer, primary_key=True)
    evaluation_id = db.Column(
        db.Integer,
        db.ForeignKey("evaluations.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    criterion_id = db.Column(
        db.Integer,
        db.ForeignKey("rubric_criteria.id", ondelete="CASCADE"),
        nullable=False,
    )
    marks_awarded = db.Column(db.Float, nullable=False)

    evaluation = db.relationship("Evaluation", back_populates="scores")
    criterion = db.relationship("RubricCriterion", back_populates="scores")

    def __repr__(self) -> str:
        return f"<EvaluationScore eval={self.evaluation_id} crit={self.criterion_id} marks={self.marks_awarded}>"
