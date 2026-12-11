"""Verification tests for Stage 1 (models, constraints, admin seed) and Stage 2 (auth, RBAC, CSRF)."""

import os
import re
import tempfile
import unittest
from datetime import date, datetime, time

from sqlalchemy import inspect, text
from sqlalchemy.exc import IntegrityError

from app import create_app, init_database
from config import Config
from extensions import db
from models import (
    Booking,
    BookingHistory,
    Course,
    Evaluation,
    EvaluationScore,
    Examination,
    ExaminationSlot,
    ExaminerAssignment,
    RubricCriterion,
    User,
)
from models.booking import ACTION_BOOKED, BOOKING_BOOKED, BOOKING_CANCELLED
from models.evaluation import EVAL_SUBMITTED
from models.user import ROLE_ADMIN, ROLE_EXAMINER, ROLE_STUDENT


def _extract_csrf(html_bytes: bytes) -> str:
    match = re.search(rb'name="csrf_token"\s+value="([^"]+)"', html_bytes)
    if not match:
        raise AssertionError("CSRF token input not found in response HTML")
    return match.group(1).decode("utf-8")


class Stage1And2TestCase(unittest.TestCase):
    """Test database schema, constraints, admin seeding, auth, CSRF, and RBAC."""

    def setUp(self):
        self.db_fd, self.db_path = tempfile.mkstemp(suffix=".db")

        class TestConfig(Config):
            TESTING = True
            SQLALCHEMY_DATABASE_URI = f"sqlite:///{self.db_path}"
            SESSION_COOKIE_SECURE = False

        self.app = create_app(TestConfig)
        # Verify create_app() does NOT create tables at import/factory time until init_database runs
        with self.app.app_context():
            self.assertEqual(inspect(db.engine).get_table_names(), [])
        init_database(self.app)
        self.client = self.app.test_client()

    def tearDown(self):
        with self.app.app_context():
            db.session.remove()
            db.engine.dispose()
        os.close(self.db_fd)
        if os.path.exists(self.db_path):
            os.unlink(self.db_path)

    def test_tables_created_foreign_keys_enabled_and_admin_seeded(self):
        with self.app.app_context():
            tables = set(inspect(db.engine).get_table_names())
            expected = {
                "users",
                "courses",
                "examinations",
                "examiner_assignments",
                "rubric_criteria",
                "examination_slots",
                "bookings",
                "booking_histories",
                "evaluations",
                "evaluation_scores",
            }
            self.assertTrue(expected.issubset(tables))

            fk_on = db.session.execute(text("PRAGMA foreign_keys")).scalar()
            self.assertEqual(fk_on, 1)

            admins = User.query.filter_by(role=ROLE_ADMIN).all()
            self.assertEqual(len(admins), 1)
            self.assertEqual(admins[0].email, "admin@emp.local")
            self.assertNotEqual(admins[0].password_hash, "admin123")
            self.assertTrue(admins[0].check_password("admin123"))
            self.assertFalse(admins[0].check_password("wrongpass"))

            # Idempotent re-run
            init_database(self.app)
            self.assertEqual(User.query.filter_by(role=ROLE_ADMIN).count(), 1)

    def test_relationships_foreign_keys_and_constraints(self):
        with self.app.app_context():
            # Invalid role check constraint
            bad_user = User(
                user_code="BAD-001",
                full_name="Bad Role",
                email="bad@example.com",
                password_hash="hash",
                role="superuser",
            )
            db.session.add(bad_user)
            with self.assertRaises(IntegrityError):
                db.session.commit()
            db.session.rollback()

            # Invalid foreign key blocked by PRAGMA foreign_keys=ON
            orphan_exam = Examination(
                course_id=99999,
                title="Orphan Exam",
                exam_type="Viva",
                duration_minutes=20,
                max_marks=100,
                slot_creation_start=datetime(2026, 12, 12, 9, 0),
                slot_creation_end=datetime(2026, 12, 13, 9, 0),
                booking_start=datetime(2026, 12, 13, 9, 0),
                booking_end=datetime(2026, 12, 15, 9, 0),
            )
            db.session.add(orphan_exam)
            with self.assertRaises(IntegrityError):
                db.session.commit()
            db.session.rollback()

            # Full entity graph
            course = Course(code="CS102", name="MAD-1")
            db.session.add(course)
            examiner = User(
                user_code="EXM-0001",
                full_name="Dr. Examiner",
                email="examiner@example.com",
                role=ROLE_EXAMINER,
                department="CS",
                phone="9999999999",
                is_approved=True,
            )
            examiner.set_password("secret123")
            student = User(
                user_code="STU-0001",
                full_name="Student One",
                email="student@example.com",
                role=ROLE_STUDENT,
            )
            student.set_password("secret123")
            db.session.add_all([examiner, student])
            db.session.flush()

            exam = Examination(
                course_id=course.id,
                title="MAD-1 Viva",
                exam_type="Viva",
                duration_minutes=20,
                max_marks=100,
                slot_creation_start=datetime(2026, 12, 12, 9, 0),
                slot_creation_end=datetime(2026, 12, 13, 9, 0),
                booking_start=datetime(2026, 12, 13, 9, 0),
                booking_end=datetime(2026, 12, 15, 9, 0),
            )
            db.session.add(exam)
            db.session.flush()

            assignment = ExaminerAssignment(examination_id=exam.id, examiner_id=examiner.id)
            c1 = RubricCriterion(examination_id=exam.id, title="Tech", max_marks=60, weightage=60, display_order=1)
            c2 = RubricCriterion(examination_id=exam.id, title="Demo", max_marks=40, weightage=40, display_order=2)
            db.session.add_all([assignment, c1, c2])
            db.session.flush()

            self.assertEqual(exam.rubric_total_marks, 100.0)
            self.assertTrue(exam.is_rubric_consistent())
            self.assertIsNone(exam.validate_windows())

            slot1 = ExaminationSlot(
                examination_id=exam.id,
                examiner_id=examiner.id,
                slot_date=date(2026, 12, 16),
                start_time=time(10, 0),
                end_time=time(10, 20),
                max_capacity=3,
                available_seats=3,
            )
            slot2 = ExaminationSlot(
                examination_id=exam.id,
                examiner_id=examiner.id,
                slot_date=date(2026, 12, 16),
                start_time=time(10, 20),
                end_time=time(10, 40),
                max_capacity=3,
                available_seats=3,
            )
            db.session.add_all([slot1, slot2])
            db.session.flush()

            b1 = Booking(
                booking_code="BKG-0001",
                examination_id=exam.id,
                slot_id=slot1.id,
                student_id=student.id,
                status=BOOKING_BOOKED,
            )
            db.session.add(b1)
            db.session.flush()

            bh = BookingHistory(
                booking_id=b1.id,
                action=ACTION_BOOKED,
                new_slot_id=slot1.id,
                actor_id=student.id,
            )
            ev = Evaluation(
                booking_id=b1.id,
                examiner_id=examiner.id,
                total_marks=85,
                remarks="Good work",
                status=EVAL_SUBMITTED,
            )
            db.session.add_all([bh, ev])
            db.session.flush()

            s1 = EvaluationScore(evaluation_id=ev.id, criterion_id=c1.id, marks_awarded=50)
            s2 = EvaluationScore(evaluation_id=ev.id, criterion_id=c2.id, marks_awarded=35)
            db.session.add_all([s1, s2])
            db.session.commit()

            # Duplicate active booking blocked; cancelling allows rebooking
            b_dup = Booking(
                booking_code="BKG-0002",
                examination_id=exam.id,
                slot_id=slot2.id,
                student_id=student.id,
                status=BOOKING_BOOKED,
            )
            db.session.add(b_dup)
            with self.assertRaises(IntegrityError):
                db.session.commit()
            db.session.rollback()

            b1_db = db.session.get(Booking, b1.id)
            b1_db.status = BOOKING_CANCELLED
            db.session.commit()

            b2 = Booking(
                booking_code="BKG-0003",
                examination_id=exam.id,
                slot_id=slot2.id,
                student_id=student.id,
                status=BOOKING_BOOKED,
            )
            db.session.add(b2)
            db.session.commit()
            self.assertEqual(Booking.query.filter_by(student_id=student.id).count(), 2)

    def test_csrf_and_error_pages(self):
        resp = self.client.post("/auth/login", data={"email": "admin@emp.local", "password": "admin123"})
        self.assertEqual(resp.status_code, 403)

        not_found = self.client.get("/nonexistent-route")
        self.assertEqual(not_found.status_code, 404)
        self.assertIn(b"Page Not Found", not_found.data)

    def test_student_registration_duplicate_email_login_and_rbac(self):
        reg_page = self.client.get("/auth/register/student")
        self.assertEqual(reg_page.status_code, 200)
        csrf = _extract_csrf(reg_page.data)

        resp = self.client.post(
            "/auth/register/student",
            data={
                "csrf_token": csrf,
                "full_name": "Alice Student",
                "email": "alice@student.edu",
                "user_code": "24F1001",
                "password": "password123",
                "confirm_password": "password123",
            },
            follow_redirects=False,
        )
        self.assertEqual(resp.status_code, 302)
        self.assertIn("/auth/login", resp.headers["Location"])

        # Duplicate email rejected
        reg_page_2 = self.client.get("/auth/register/student")
        csrf_2 = _extract_csrf(reg_page_2.data)
        dup_resp = self.client.post(
            "/auth/register/student",
            data={
                "csrf_token": csrf_2,
                "full_name": "Alice Clone",
                "email": "alice@student.edu",
                "password": "password123",
                "confirm_password": "password123",
            },
        )
        self.assertEqual(dup_resp.status_code, 400)
        self.assertIn(b"already exists", dup_resp.data)

        # Wrong password rejected
        login_page = self.client.get("/auth/login")
        csrf = _extract_csrf(login_page.data)
        bad_login = self.client.post(
            "/auth/login",
            data={"csrf_token": csrf, "email": "alice@student.edu", "password": "wrongpassword"},
        )
        self.assertEqual(bad_login.status_code, 401)
        self.assertIn(b"Invalid email or password", bad_login.data)

        # Valid student login + RBAC
        login_page = self.client.get("/auth/login")
        csrf = _extract_csrf(login_page.data)
        login_resp = self.client.post(
            "/auth/login",
            data={"csrf_token": csrf, "email": "alice@student.edu", "password": "password123"},
            follow_redirects=False,
        )
        self.assertEqual(login_resp.status_code, 302)
        self.assertIn("/student/dashboard", login_resp.headers["Location"])

        self.assertEqual(self.client.get("/student/dashboard").status_code, 200)
        self.assertEqual(self.client.get("/admin/dashboard").status_code, 403)
        self.assertEqual(self.client.get("/examiner/dashboard").status_code, 403)

    def test_examiner_registration_approval_gate_and_deactivation(self):
        reg_page = self.client.get("/auth/register/examiner")
        csrf = _extract_csrf(reg_page.data)
        reg_resp = self.client.post(
            "/auth/register/examiner",
            data={
                "csrf_token": csrf,
                "full_name": "Prof. Bob",
                "email": "bob@faculty.edu",
                "department": "Data Science",
                "phone": "9876543210",
                "password": "password123",
                "confirm_password": "password123",
            },
            follow_redirects=False,
        )
        self.assertEqual(reg_resp.status_code, 302)

        with self.app.app_context():
            bob = User.query.filter_by(email="bob@faculty.edu").first()
            self.assertIsNotNone(bob)
            self.assertFalse(bob.is_approved)
            self.assertEqual(bob.department, "Data Science")
            self.assertEqual(bob.phone, "9876543210")

        login_page = self.client.get("/auth/login")
        csrf = _extract_csrf(login_page.data)
        resp = self.client.post(
            "/auth/login",
            data={"csrf_token": csrf, "email": "bob@faculty.edu", "password": "password123"},
            follow_redirects=False,
        )
        self.assertEqual(resp.status_code, 302)
        self.assertIn("/auth/pending", resp.headers["Location"])

        pending_page = self.client.get("/auth/pending")
        self.assertEqual(pending_page.status_code, 200)
        self.assertIn(b"Account Pending Approval", pending_page.data)

        # Direct URL access blocked until approved
        dash_resp = self.client.get("/examiner/dashboard", follow_redirects=False)
        self.assertEqual(dash_resp.status_code, 302)
        self.assertIn("/auth/pending", dash_resp.headers["Location"])

        # Approve examiner -> access granted
        with self.app.app_context():
            bob = User.query.filter_by(email="bob@faculty.edu").first()
            bob.is_approved = True
            db.session.commit()

        self.assertEqual(self.client.get("/examiner/dashboard").status_code, 200)
        self.assertEqual(self.client.get("/admin/dashboard").status_code, 403)
        self.assertEqual(self.client.get("/student/dashboard").status_code, 403)

        # Deactivate examiner -> session invalidated and login rejected
        with self.app.app_context():
            bob = User.query.filter_by(email="bob@faculty.edu").first()
            bob.is_active = False
            db.session.commit()

        blocked = self.client.get("/examiner/dashboard", follow_redirects=False)
        self.assertEqual(blocked.status_code, 302)
        self.assertIn("/auth/login", blocked.headers["Location"])

        login_page = self.client.get("/auth/login")
        csrf = _extract_csrf(login_page.data)
        deact_resp = self.client.post(
            "/auth/login",
            data={"csrf_token": csrf, "email": "bob@faculty.edu", "password": "password123"},
        )
        self.assertEqual(deact_resp.status_code, 403)

    def test_admin_login_and_logout(self):
        login_page = self.client.get("/auth/login")
        csrf = _extract_csrf(login_page.data)
        resp = self.client.post(
            "/auth/login",
            data={"csrf_token": csrf, "email": "admin@emp.local", "password": "admin123"},
            follow_redirects=False,
        )
        self.assertEqual(resp.status_code, 302)
        self.assertIn("/admin/dashboard", resp.headers["Location"])

        admin_dash = self.client.get("/admin/dashboard")
        self.assertEqual(admin_dash.status_code, 200)
        self.assertEqual(self.client.get("/student/dashboard").status_code, 403)
        logout_csrf = _extract_csrf(admin_dash.data)

        logout_resp = self.client.post(
            "/auth/logout",
            data={"csrf_token": logout_csrf},
            follow_redirects=False,
        )
        self.assertEqual(logout_resp.status_code, 302)
        self.assertIn("/auth/login", logout_resp.headers["Location"])

        after_logout = self.client.get("/admin/dashboard", follow_redirects=False)
        self.assertEqual(after_logout.status_code, 302)
        self.assertIn("/auth/login", after_logout.headers["Location"])


if __name__ == "__main__":
    unittest.main()
