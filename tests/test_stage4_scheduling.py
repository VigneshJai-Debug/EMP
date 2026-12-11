"""Stage 4 verification tests: Examiner Scheduling and Slot Management."""

import os
import re
import tempfile
import unittest
from datetime import date, time, timedelta

from app import create_app, init_database
from config import Config
from extensions import db, local_now
from models import (
    Booking,
    Course,
    Examination,
    ExaminationSlot,
    ExaminerAssignment,
    RubricCriterion,
    User,
)
from models.booking import BOOKING_BOOKED
from models.examination import (
    STATUS_BOOKING_OPEN,
    STATUS_DRAFT,
    STATUS_SLOT_CREATION,
)
from models.slot import SLOT_AVAILABLE, SLOT_CANCELLED
from models.user import ROLE_EXAMINER, ROLE_STUDENT
from services.scheduling_service import create_slot


def _extract_csrf(html_bytes: bytes) -> str:
    match = re.search(rb'name="csrf_token"\s+value="([^"]+)"', html_bytes)
    if not match:
        raise AssertionError("CSRF token input not found in response HTML")
    return match.group(1).decode("utf-8")


class Stage4SchedulingTestCase(unittest.TestCase):
    """Test examiner dashboard, authorization, slot creation, overlap prevention, editing, cancellation, and admin overview."""

    def setUp(self):
        self.db_fd, self.db_path = tempfile.mkstemp(suffix=".db")

        class TestConfig(Config):
            TESTING = True
            SQLALCHEMY_DATABASE_URI = f"sqlite:///{self.db_path}"
            SESSION_COOKIE_SECURE = False

        self.app = create_app(TestConfig)
        init_database(self.app)
        self.client = self.app.test_client()

    def tearDown(self):
        with self.app.app_context():
            db.session.remove()
            db.engine.dispose()
        os.close(self.db_fd)
        if os.path.exists(self.db_path):
            os.unlink(self.db_path)

    def _create_user(self, code: str, email: str, role: str, approved: bool = True, active: bool = True) -> User:
        with self.app.app_context():
            u = User(
                user_code=code,
                full_name=f"User {code}",
                email=email,
                role=role,
                department="CS",
                phone="9999999999",
                is_approved=approved,
                is_active=active,
            )
            u.set_password("secret123")
            db.session.add(u)
            db.session.commit()
            return db.session.get(User, u.id)

    def _login(self, email: str, password: str) -> str:
        page = self.client.get("/auth/login")
        csrf = _extract_csrf(page.data)
        resp = self.client.post(
            "/auth/login",
            data={"csrf_token": csrf, "email": email, "password": password},
            follow_redirects=False,
        )
        self.assertEqual(resp.status_code, 302)
        return csrf

    def _get_csrf(self, url: str) -> str:
        resp = self.client.get(url)
        self.assertEqual(resp.status_code, 200)
        return _extract_csrf(resp.data)

    def _create_exam(
        self,
        course_code: str,
        title: str,
        status: str = STATUS_SLOT_CREATION,
        slot_start_delta: timedelta = timedelta(hours=-1),
        slot_end_delta: timedelta = timedelta(hours=2),
        book_start_delta: timedelta = timedelta(hours=2),
        book_end_delta: timedelta = timedelta(hours=6),
        consistent_rubric: bool = True,
    ) -> int:
        with self.app.app_context():
            now = local_now()
            course = Course.query.filter_by(code=course_code).first()
            if not course:
                course = Course(code=course_code, name=f"Course {course_code}")
                db.session.add(course)
                db.session.flush()

            exam = Examination(
                course_id=course.id,
                title=title,
                exam_type="Viva",
                duration_minutes=20,
                max_marks=100,
                slot_creation_start=now + slot_start_delta,
                slot_creation_end=now + slot_end_delta,
                booking_start=now + book_start_delta,
                booking_end=now + book_end_delta,
                status=status,
            )
            db.session.add(exam)
            db.session.flush()

            if consistent_rubric:
                db.session.add(RubricCriterion(examination_id=exam.id, title="Total", max_marks=100, weightage=100))

            db.session.commit()
            return exam.id

    def _assign(self, exam_id: int, examiner_id: int) -> None:
        with self.app.app_context():
            db.session.add(ExaminerAssignment(examination_id=exam_id, examiner_id=examiner_id))
            db.session.commit()

    def test_01_assigned_vs_unassigned_and_role_restrictions(self):
        ex1 = self._create_user("EXM-01", "ex1@emp.test", ROLE_EXAMINER, approved=True)
        ex2 = self._create_user("EXM-02", "ex2@emp.test", ROLE_EXAMINER, approved=True)
        pending_ex = self._create_user("EXM-03", "ex3@emp.test", ROLE_EXAMINER, approved=False)
        inactive_ex = self._create_user("EXM-04", "ex4@emp.test", ROLE_EXAMINER, approved=True, active=False)
        self._create_user("STU-01", "stu1@emp.test", ROLE_STUDENT)

        exam1_id = self._create_exam("CS201", "Assigned Exam")
        exam2_id = self._create_exam("CS202", "Unassigned Exam")
        self._assign(exam1_id, ex1.id)
        self._assign(exam2_id, ex2.id)

        # Student blocked from examiner routes
        self._login("stu1@emp.test", "secret123")
        for url in [
            "/examiner/dashboard",
            "/examiner/examinations",
            f"/examiner/examinations/{exam1_id}",
            f"/examiner/examinations/{exam1_id}/slots/new",
            "/examiner/slots",
        ]:
            self.assertEqual(self.client.get(url).status_code, 403)
        csrf = self._get_csrf("/student/dashboard")
        self.client.post("/auth/logout", data={"csrf_token": csrf})

        # Unapproved examiner blocked from slot creation routes & service
        self._login("ex3@emp.test", "secret123")
        resp_unapp = self.client.get(f"/examiner/examinations/{exam1_id}/slots/new", follow_redirects=False)
        self.assertEqual(resp_unapp.status_code, 302)
        self.assertIn("/auth/pending", resp_unapp.headers["Location"])
        with self.app.app_context():
            u_pending = db.session.get(User, pending_ex.id)
            u_inactive = db.session.get(User, inactive_ex.id)
            e1 = db.session.get(Examination, exam1_id)
            _, err_p = create_slot(u_pending, e1, date(2026, 12, 20), time(10, 0), time(10, 30), 2)
            _, err_i = create_slot(u_inactive, e1, date(2026, 12, 20), time(10, 0), time(10, 30), 2)
            self.assertIn("approved and active", err_p)
            self.assertIn("approved and active", err_i)
        csrf = self._get_csrf("/auth/pending")
        self.client.post("/auth/logout", data={"csrf_token": csrf})

        # Approved ex1 can view exam1, blocked (403) from exam2
        self._login("ex1@emp.test", "secret123")
        self.assertEqual(self.client.get("/examiner/dashboard").status_code, 200)
        ex_list = self.client.get("/examiner/examinations")
        self.assertIn(b"Assigned Exam", ex_list.data)
        self.assertNotIn(b"Unassigned Exam", ex_list.data)
        self.assertEqual(self.client.get(f"/examiner/examinations/{exam1_id}").status_code, 200)
        self.assertEqual(self.client.get(f"/examiner/examinations/{exam2_id}").status_code, 403)
        self.assertEqual(self.client.get(f"/examiner/examinations/{exam2_id}/slots/new").status_code, 403)

    def test_02_window_and_rubric_enforcement_for_slot_creation(self):
        ex1 = self._create_user("EXM-10", "ex10@emp.test", ROLE_EXAMINER, approved=True)

        # 1) Before window opens
        early_id = self._create_exam(
            "CS301", "Future Window Exam",
            status=STATUS_SLOT_CREATION,
            slot_start_delta=timedelta(hours=1),
            slot_end_delta=timedelta(hours=3),
            book_start_delta=timedelta(hours=3),
            book_end_delta=timedelta(hours=6),
        )
        # 2) After window closes
        late_id = self._create_exam(
            "CS302", "Expired Window Exam",
            status=STATUS_SLOT_CREATION,
            slot_start_delta=timedelta(hours=-4),
            slot_end_delta=timedelta(hours=-1),
            book_start_delta=timedelta(hours=1),
            book_end_delta=timedelta(hours=5),
        )
        # 3) Status is Draft or Booking Open
        draft_id = self._create_exam("CS303", "Draft Exam", status=STATUS_DRAFT)
        booking_id = self._create_exam(
            "CS304", "Booking Exam",
            status=STATUS_BOOKING_OPEN,
            slot_start_delta=timedelta(hours=-3),
            slot_end_delta=timedelta(hours=-1),
            book_start_delta=timedelta(hours=-1),
            book_end_delta=timedelta(hours=4),
        )
        # 4) Inconsistent rubric
        bad_rubric_id = self._create_exam("CS305", "No Rubric Exam", status=STATUS_SLOT_CREATION, consistent_rubric=False)

        for eid in (early_id, late_id, draft_id, booking_id, bad_rubric_id):
            self._assign(eid, ex1.id)

        self._login("ex10@emp.test", "secret123")
        csrf = self._get_csrf("/examiner/dashboard")

        for eid, expected_text in [
            (early_id, b"has not started yet"),
            (late_id, b"closed"),
            (draft_id, b"not open"),
            (booking_id, b"not open"),
            (bad_rubric_id, b"consistent rubric"),
        ]:
            resp = self.client.post(
                f"/examiner/examinations/{eid}/slots/new",
                data={
                    "csrf_token": csrf,
                    "slot_date": "2026-12-25",
                    "start_time": "10:00",
                    "end_time": "10:30",
                    "max_capacity": "3",
                },
            )
            self.assertEqual(resp.status_code, 400)
            self.assertIn(expected_text, resp.data)

    def test_03_slot_creation_capacity_multiple_slots_and_overlaps(self):
        ex1 = self._create_user("EXM-20", "ex20@emp.test", ROLE_EXAMINER, approved=True)
        exam_a = self._create_exam("CS401", "MAD-1 Viva")
        exam_b = self._create_exam("CS402", "MAD-2 Viva")
        self._assign(exam_a, ex1.id)
        self._assign(exam_b, ex1.id)

        self._login("ex20@emp.test", "secret123")
        csrf = self._get_csrf(f"/examiner/examinations/{exam_a}/slots/new")

        # Missing CSRF rejected
        no_csrf = self.client.post(
            f"/examiner/examinations/{exam_a}/slots/new",
            data={"slot_date": "2026-12-25", "start_time": "10:00", "end_time": "11:00", "max_capacity": "3"},
        )
        self.assertEqual(no_csrf.status_code, 403)

        # Invalid capacity & invalid time range rejected
        bad_cap = self.client.post(
            f"/examiner/examinations/{exam_a}/slots/new",
            data={"csrf_token": csrf, "slot_date": "2026-12-25", "start_time": "10:00", "end_time": "11:00", "max_capacity": "0"},
        )
        self.assertEqual(bad_cap.status_code, 400)
        self.assertIn(b"positive integer", bad_cap.data)

        bad_time = self.client.post(
            f"/examiner/examinations/{exam_a}/slots/new",
            data={"csrf_token": csrf, "slot_date": "2026-12-25", "start_time": "11:00", "end_time": "10:00", "max_capacity": "3"},
        )
        self.assertEqual(bad_time.status_code, 400)
        self.assertIn(b"End time must be later", bad_time.data)

        # Create 10:00-11:00 with capacity 3 (forged available_seats=1 must be ignored)
        ok1 = self.client.post(
            f"/examiner/examinations/{exam_a}/slots/new",
            data={
                "csrf_token": csrf,
                "slot_date": "2026-12-25",
                "start_time": "10:00",
                "end_time": "11:00",
                "max_capacity": "3",
                "available_seats": "1",
            },
            follow_redirects=False,
        )
        self.assertEqual(ok1.status_code, 302)

        with self.app.app_context():
            slot = ExaminationSlot.query.filter_by(examination_id=exam_a, examiner_id=ex1.id).first()
            self.assertEqual(slot.max_capacity, 3)
            self.assertEqual(slot.available_seats, 3)
            self.assertEqual(slot.status, SLOT_AVAILABLE)

        # Overlapping slots on same exam rejected: 10:30-11:30, 09:30-10:30, 10:00-11:00
        for st, et in [("10:30", "11:30"), ("09:30", "10:30"), ("10:00", "11:00")]:
            ov = self.client.post(
                f"/examiner/examinations/{exam_a}/slots/new",
                data={"csrf_token": csrf, "slot_date": "2026-12-25", "start_time": st, "end_time": et, "max_capacity": "2"},
            )
            self.assertEqual(ov.status_code, 400)
            self.assertIn(b"overlaps", ov.data)

        # Overlap across DIFFERENT examination (exam_b) rejected
        ov_other = self.client.post(
            f"/examiner/examinations/{exam_b}/slots/new",
            data={"csrf_token": csrf, "slot_date": "2026-12-25", "start_time": "10:15", "end_time": "10:45", "max_capacity": "2"},
        )
        self.assertEqual(ov_other.status_code, 400)
        self.assertIn(b"overlaps", ov_other.data)

        # Adjacent non-overlapping slots accepted: 09:00-10:00 and 11:00-12:00
        for st, et in [("09:00", "10:00"), ("11:00", "12:00")]:
            adj = self.client.post(
                f"/examiner/examinations/{exam_a}/slots/new",
                data={"csrf_token": csrf, "slot_date": "2026-12-25", "start_time": st, "end_time": et, "max_capacity": "4"},
                follow_redirects=False,
            )
            self.assertEqual(adj.status_code, 302)

        with self.app.app_context():
            self.assertEqual(ExaminationSlot.query.filter_by(examination_id=exam_a, examiner_id=ex1.id).count(), 3)

    def test_04_slot_edit_cancellation_and_cancelled_slot_reuse(self):
        ex1 = self._create_user("EXM-30", "ex30@emp.test", ROLE_EXAMINER, approved=True)
        ex2 = self._create_user("EXM-31", "ex31@emp.test", ROLE_EXAMINER, approved=True)
        stu = self._create_user("STU-30", "stu30@emp.test", ROLE_STUDENT)
        exam_id = self._create_exam("CS501", "Edit Cancel Exam")
        self._assign(exam_id, ex1.id)
        self._assign(exam_id, ex2.id)

        self._login("ex30@emp.test", "secret123")
        csrf = self._get_csrf(f"/examiner/examinations/{exam_id}/slots/new")

        # Create two slots: 09:00-10:00 and 10:00-11:00
        self.client.post(
            f"/examiner/examinations/{exam_id}/slots/new",
            data={"csrf_token": csrf, "slot_date": "2026-12-26", "start_time": "09:00", "end_time": "10:00", "max_capacity": "3"},
        )
        self.client.post(
            f"/examiner/examinations/{exam_id}/slots/new",
            data={"csrf_token": csrf, "slot_date": "2026-12-26", "start_time": "10:00", "end_time": "11:00", "max_capacity": "3"},
        )

        with self.app.app_context():
            slots = ExaminationSlot.query.filter_by(examiner_id=ex1.id).order_by(ExaminationSlot.start_time).all()
            s1_id, s2_id = slots[0].id, slots[1].id

        # Editing s1 to overlap s2 (09:30-10:30) is rejected
        edit_ov = self.client.post(
            f"/examiner/slots/{s1_id}/edit",
            data={"csrf_token": csrf, "slot_date": "2026-12-26", "start_time": "09:30", "end_time": "10:30", "max_capacity": "3"},
        )
        self.assertEqual(edit_ov.status_code, 400)
        self.assertIn(b"overlaps", edit_ov.data)

        # Valid edit on s1 (08:30-09:30, capacity 5) succeeds
        edit_ok = self.client.post(
            f"/examiner/slots/{s1_id}/edit",
            data={"csrf_token": csrf, "slot_date": "2026-12-26", "start_time": "08:30", "end_time": "09:30", "max_capacity": "5"},
            follow_redirects=False,
        )
        self.assertEqual(edit_ok.status_code, 302)
        with self.app.app_context():
            s1 = db.session.get(ExaminationSlot, s1_id)
            self.assertEqual(s1.max_capacity, 5)
            self.assertEqual(s1.available_seats, 5)

        # Cancel empty slot s2 -> status becomes Cancelled (not deleted)
        cancel_ok = self.client.post(
            f"/examiner/slots/{s2_id}/cancel",
            data={"csrf_token": csrf},
            follow_redirects=False,
        )
        self.assertEqual(cancel_ok.status_code, 302)
        with self.app.app_context():
            s2 = db.session.get(ExaminationSlot, s2_id)
            self.assertIsNotNone(s2)
            self.assertEqual(s2.status, SLOT_CANCELLED)

        # Cancelled slot does not block scheduling 10:00-11:00 again
        reuse_ok = self.client.post(
            f"/examiner/examinations/{exam_id}/slots/new",
            data={"csrf_token": csrf, "slot_date": "2026-12-26", "start_time": "10:00", "end_time": "11:00", "max_capacity": "2"},
            follow_redirects=False,
        )
        self.assertEqual(reuse_ok.status_code, 302)

        # Create active booking on s1 -> cancellation must be blocked
        with self.app.app_context():
            s1 = db.session.get(ExaminationSlot, s1_id)
            s1.available_seats = 4
            db.session.add(
                Booking(
                    booking_code="BKG-777",
                    examination_id=exam_id,
                    slot_id=s1_id,
                    student_id=stu.id,
                    status=BOOKING_BOOKED,
                )
            )
            db.session.commit()

        cancel_blocked = self.client.post(
            f"/examiner/slots/{s1_id}/cancel",
            data={"csrf_token": csrf},
            follow_redirects=True,
        )
        self.assertEqual(cancel_blocked.status_code, 200)
        self.assertIn(b"already has active bookings", cancel_blocked.data)

        # Once booking opens, editing even an unbooked slot is blocked
        with self.app.app_context():
            newest = (
                ExaminationSlot.query.filter_by(examiner_id=ex1.id, status=SLOT_AVAILABLE)
                .order_by(ExaminationSlot.id.desc())
                .first()
            )
            newest_id = newest.id
            exam = db.session.get(Examination, exam_id)
            now = local_now()
            exam.slot_creation_start = now - timedelta(hours=3)
            exam.slot_creation_end = now - timedelta(hours=1)
            exam.booking_start = now - timedelta(hours=1)
            exam.booking_end = now + timedelta(hours=3)
            exam.status = STATUS_BOOKING_OPEN
            db.session.commit()

        edit_after_booking = self.client.post(
            f"/examiner/slots/{newest_id}/edit",
            data={"csrf_token": csrf, "slot_date": "2026-12-26", "start_time": "11:00", "end_time": "12:00", "max_capacity": "2"},
        )
        self.assertEqual(edit_after_booking.status_code, 400)
        self.assertIn(b"Booking Open", edit_after_booking.data)

        # Other examiner ex2 cannot edit/cancel ex1's slots (403)
        self.client.post("/auth/logout", data={"csrf_token": csrf})
        self._login("ex31@emp.test", "secret123")
        self.assertEqual(self.client.get(f"/examiner/slots/{newest_id}").status_code, 403)
        self.assertEqual(self.client.get(f"/examiner/slots/{newest_id}/edit").status_code, 403)

    def test_05_examiner_dashboard_metrics_and_admin_slot_overview(self):
        ex1 = self._create_user("EXM-40", "ex40@emp.test", ROLE_EXAMINER, approved=True)
        ex2 = self._create_user("EXM-41", "ex41@emp.test", ROLE_EXAMINER, approved=True)
        exam_id = self._create_exam("CS601", "Overview Exam")
        self._assign(exam_id, ex1.id)
        self._assign(exam_id, ex2.id)

        with self.app.app_context():
            db.session.add(
                ExaminationSlot(
                    examination_id=exam_id,
                    examiner_id=ex1.id,
                    slot_date=date(2026, 12, 28),
                    start_time=time(10, 0),
                    end_time=time(10, 30),
                    max_capacity=4,
                    available_seats=2,
                    status=SLOT_AVAILABLE,
                )
            )
            db.session.add(
                ExaminationSlot(
                    examination_id=exam_id,
                    examiner_id=ex2.id,
                    slot_date=date(2026, 12, 29),
                    start_time=time(14, 0),
                    end_time=time(14, 30),
                    max_capacity=3,
                    available_seats=3,
                    status=SLOT_AVAILABLE,
                )
            )
            db.session.commit()

        # Examiner dashboard scoped only to ex1
        self._login("ex40@emp.test", "secret123")
        dash = self.client.get("/examiner/dashboard")
        self.assertEqual(dash.status_code, 200)
        self.assertIn(b"Overview Exam", dash.data)
        ex1_slots = self.client.get("/examiner/slots")
        self.assertIn(b"2026-12-28", ex1_slots.data)
        self.assertNotIn(b"2026-12-29", ex1_slots.data)

        csrf = self._get_csrf("/examiner/dashboard")
        self.client.post("/auth/logout", data={"csrf_token": csrf})

        # Admin sees both examiners' slots and can filter
        self._login("admin@emp.local", "admin123")
        admin_slots = self.client.get("/admin/slots")
        self.assertEqual(admin_slots.status_code, 200)
        self.assertIn(b"2026-12-28", admin_slots.data)
        self.assertIn(b"2026-12-29", admin_slots.data)

        filtered = self.client.get(f"/admin/slots?examiner_id={ex2.id}&slot_date=2026-12-29")
        self.assertEqual(filtered.status_code, 200)
        self.assertIn(b"2026-12-29", filtered.data)
        self.assertNotIn(b"2026-12-28", filtered.data)


if __name__ == "__main__":
    unittest.main()
