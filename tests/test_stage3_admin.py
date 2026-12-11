"""Stage 3 verification tests: Admin Core Management."""

import os
import re
import tempfile
import unittest
from datetime import date, datetime, time, timedelta

from app import create_app, init_database
from config import Config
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
from models.booking import BOOKING_BOOKED
from models.evaluation import EVAL_SUBMITTED
from models.examination import (
    STATUS_BOOKING_OPEN,
    STATUS_CLOSED,
    STATUS_COMPLETED,
    STATUS_DRAFT,
    STATUS_SLOT_CREATION,
)
from models.user import ROLE_ADMIN, ROLE_EXAMINER, ROLE_STUDENT


def _extract_csrf(html_bytes: bytes) -> str:
    match = re.search(rb'name="csrf_token"\s+value="([^"]+)"', html_bytes)
    if not match:
        raise AssertionError("CSRF token input not found in response HTML")
    return match.group(1).decode("utf-8")


class Stage3AdminTestCase(unittest.TestCase):
    """Comprehensive tests for Admin dashboard, courses, exams, examiners, assignments, rubrics, search, and CSRF."""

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

    def _get_csrf(self, url: str = "/admin/dashboard") -> str:
        resp = self.client.get(url)
        self.assertEqual(resp.status_code, 200)
        return _extract_csrf(resp.data)

    def _create_user(self, code: str, email: str, role: str, approved: bool = True, active: bool = True) -> User:
        with self.app.app_context():
            u = User(
                user_code=code,
                full_name=f"{role.title()} {code}",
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

    def test_01_admin_route_access_and_cross_role_blocking(self):
        self._create_user("STU-101", "stu101@emp.test", ROLE_STUDENT)
        self._create_user("EXM-101", "exm101@emp.test", ROLE_EXAMINER, approved=True)

        admin_routes = [
            "/admin/dashboard",
            "/admin/courses",
            "/admin/courses/new",
            "/admin/examinations",
            "/admin/examinations/new",
            "/admin/examiners",
            "/admin/assignments",
        ]

        # Student blocked from all Admin routes
        self._login("stu101@emp.test", "secret123")
        for route in admin_routes:
            self.assertEqual(self.client.get(route).status_code, 403, f"Student accessed {route}")

        # Logout and test approved Examiner blocked from all Admin routes
        csrf = self._get_csrf("/student/dashboard")
        self.client.post("/auth/logout", data={"csrf_token": csrf})

        self._login("exm101@emp.test", "secret123")
        for route in admin_routes:
            self.assertEqual(self.client.get(route).status_code, 403, f"Examiner accessed {route}")

        csrf = self._get_csrf("/examiner/dashboard")
        self.client.post("/auth/logout", data={"csrf_token": csrf})

        # Admin can access all Admin routes
        self._login("admin@emp.local", "admin123")
        for route in admin_routes:
            self.assertEqual(self.client.get(route).status_code, 200, f"Admin failed on {route}")

    def test_02_csrf_required_on_admin_mutations(self):
        self._login("admin@emp.local", "admin123")
        self.assertEqual(
            self.client.post("/admin/courses/new", data={"code": "CS101", "name": "Course 1"}).status_code,
            403,
        )

    def test_03_course_crud_duplicate_rejection_and_delete_guard(self):
        self._login("admin@emp.local", "admin123")
        csrf = self._get_csrf("/admin/courses/new")

        # Create
        resp = self.client.post(
            "/admin/courses/new",
            data={"csrf_token": csrf, "code": " bscs2003 ", "name": " MAD-1 ", "description": "Web", "is_active": "on"},
            follow_redirects=False,
        )
        self.assertEqual(resp.status_code, 302)

        with self.app.app_context():
            c = Course.query.filter_by(code="BSCS2003").first()
            self.assertIsNotNone(c)
            self.assertEqual(c.name, "MAD-1")
            cid = c.id

        # Duplicate course code rejected
        dup = self.client.post(
            "/admin/courses/new",
            data={"csrf_token": csrf, "code": "bscs2003", "name": "Duplicate", "is_active": "on"},
        )
        self.assertEqual(dup.status_code, 400)
        self.assertIn(b"already exists", dup.data)

        # Edit
        edit_resp = self.client.post(
            f"/admin/courses/{cid}/edit",
            data={"csrf_token": csrf, "code": "BSCS2003", "name": "Modern App Dev I", "description": "Updated", "is_active": "on"},
            follow_redirects=False,
        )
        self.assertEqual(edit_resp.status_code, 302)

        # Deactivate
        self.client.post(f"/admin/courses/{cid}/toggle-active", data={"csrf_token": csrf})
        with self.app.app_context():
            self.assertFalse(db.session.get(Course, cid).is_active)

        # Delete blocked when examination exists
        with self.app.app_context():
            now = local_now()
            exam = Examination(
                course_id=cid,
                title="Viva",
                exam_type="Viva",
                duration_minutes=20,
                max_marks=100,
                slot_creation_start=now - timedelta(hours=1),
                slot_creation_end=now + timedelta(hours=1),
                booking_start=now + timedelta(hours=1),
                booking_end=now + timedelta(hours=3),
            )
            db.session.add(exam)
            db.session.commit()

        del_resp = self.client.post(f"/admin/courses/{cid}/delete", data={"csrf_token": csrf}, follow_redirects=True)
        self.assertEqual(del_resp.status_code, 200)
        self.assertIn(b"Cannot delete a course", del_resp.data)
        with self.app.app_context():
            self.assertIsNotNone(db.session.get(Course, cid))

    def test_04_examination_crud_timeline_validation_and_lifecycle(self):
        self._login("admin@emp.local", "admin123")
        csrf = self._get_csrf("/admin/courses/new")
        self.client.post(
            "/admin/courses/new",
            data={"csrf_token": csrf, "code": "MAD1", "name": "MAD-1", "is_active": "on"},
        )
        with self.app.app_context():
            cid = Course.query.filter_by(code="MAD1").first().id

        now = local_now()
        fmt = "%Y-%m-%dT%H:%M"

        # Invalid timeline: slot_creation_end > booking_start
        bad_resp = self.client.post(
            "/admin/examinations/new",
            data={
                "csrf_token": csrf,
                "course_id": str(cid),
                "title": "Bad Timeline Exam",
                "exam_type": "Viva",
                "duration_minutes": "20",
                "max_marks": "100",
                "slot_creation_start": (now - timedelta(hours=2)).strftime(fmt),
                "slot_creation_end": (now + timedelta(hours=4)).strftime(fmt),
                "booking_start": (now + timedelta(hours=2)).strftime(fmt),
                "booking_end": (now + timedelta(hours=6)).strftime(fmt),
            },
        )
        self.assertEqual(bad_resp.status_code, 400)
        self.assertIn(b"Slot creation must close before", bad_resp.data)

        # Create valid examination currently inside Slot Creation window
        ok_resp = self.client.post(
            "/admin/examinations/new",
            data={
                "csrf_token": csrf,
                "course_id": str(cid),
                "title": "Project Viva",
                "exam_type": "Viva",
                "duration_minutes": "20",
                "max_marks": "100",
                "slot_creation_start": (now - timedelta(hours=1)).strftime(fmt),
                "slot_creation_end": (now + timedelta(hours=2)).strftime(fmt),
                "booking_start": (now + timedelta(hours=2)).strftime(fmt),
                "booking_end": (now + timedelta(hours=6)).strftime(fmt),
            },
            follow_redirects=False,
        )
        self.assertEqual(ok_resp.status_code, 302)

        with self.app.app_context():
            exam = Examination.query.filter_by(title="Project Viva").first()
            eid = exam.id
            self.assertEqual(exam.status, STATUS_DRAFT)

        # Cannot jump Draft -> Booking Open
        jump_resp = self.client.post(
            f"/admin/examinations/{eid}/status",
            data={"csrf_token": csrf, "status": STATUS_BOOKING_OPEN},
            follow_redirects=True,
        )
        self.assertEqual(jump_resp.status_code, 200)
        self.assertIn(b"Invalid status transition", jump_resp.data)

        # Draft -> Slot Creation succeeds (within window)
        slot_resp = self.client.post(
            f"/admin/examinations/{eid}/status",
            data={"csrf_token": csrf, "status": STATUS_SLOT_CREATION},
            follow_redirects=False,
        )
        self.assertEqual(slot_resp.status_code, 302)

        # Slot Creation -> Booking Open fails when rubric is inconsistent
        open_fail = self.client.post(
            f"/admin/examinations/{eid}/status",
            data={"csrf_token": csrf, "status": STATUS_BOOKING_OPEN},
            follow_redirects=True,
        )
        self.assertEqual(open_fail.status_code, 200)
        self.assertIn(b"rubric criteria total", open_fail.data)

        # Add consistent rubric criteria (40 + 35 + 25 = 100)
        self.client.post(
            f"/admin/examinations/{eid}/rubric/add",
            data={"csrf_token": csrf, "title": "Technical Knowledge", "max_marks": "40", "weightage": "40"},
        )
        self.client.post(
            f"/admin/examinations/{eid}/rubric/add",
            data={"csrf_token": csrf, "title": "Implementation", "max_marks": "35", "weightage": "35"},
        )
        self.client.post(
            f"/admin/examinations/{eid}/rubric/add",
            data={"csrf_token": csrf, "title": "Presentation", "max_marks": "25", "weightage": "25"},
        )

        # Still blocked before booking_start
        early_open = self.client.post(
            f"/admin/examinations/{eid}/status",
            data={"csrf_token": csrf, "status": STATUS_BOOKING_OPEN},
            follow_redirects=True,
        )
        self.assertEqual(early_open.status_code, 200)
        self.assertIn(b"before the configured booking start time", early_open.data)
        with self.app.app_context():
            self.assertEqual(db.session.get(Examination, eid).status, STATUS_SLOT_CREATION)

        # Edit exam window so booking_start <= now <= booking_end and open booking
        edit_resp = self.client.post(
            f"/admin/examinations/{eid}/edit",
            data={
                "csrf_token": csrf,
                "course_id": str(cid),
                "title": "Project Viva",
                "exam_type": "Viva",
                "duration_minutes": "20",
                "max_marks": "100",
                "slot_creation_start": (now - timedelta(hours=3)).strftime(fmt),
                "slot_creation_end": (now - timedelta(hours=1)).strftime(fmt),
                "booking_start": (now - timedelta(hours=1)).strftime(fmt),
                "booking_end": (now + timedelta(hours=4)).strftime(fmt),
            },
            follow_redirects=False,
        )
        self.assertEqual(edit_resp.status_code, 302)

        open_ok = self.client.post(
            f"/admin/examinations/{eid}/status",
            data={"csrf_token": csrf, "status": STATUS_BOOKING_OPEN},
            follow_redirects=False,
        )
        self.assertEqual(open_ok.status_code, 302)

        # Close and Complete
        self.client.post(
            f"/admin/examinations/{eid}/status",
            data={"csrf_token": csrf, "status": STATUS_CLOSED},
        )
        self.client.post(
            f"/admin/examinations/{eid}/status",
            data={"csrf_token": csrf, "status": STATUS_COMPLETED},
        )
        with self.app.app_context():
            self.assertEqual(db.session.get(Examination, eid).status, STATUS_COMPLETED)

    def test_05_examiner_approval_rejection_deactivation_and_assignments(self):
        pending_ex = self._create_user("EXM-201", "pending@emp.test", ROLE_EXAMINER, approved=False, active=True)
        reject_ex = self._create_user("EXM-202", "reject@emp.test", ROLE_EXAMINER, approved=False, active=True)
        inactive_ex = self._create_user("EXM-203", "inactive@emp.test", ROLE_EXAMINER, approved=True, active=False)

        with self.app.app_context():
            now = local_now()
            course = Course(code="CS301", name="DBMS")
            db.session.add(course)
            db.session.flush()
            exam = Examination(
                course_id=course.id,
                title="DBMS Viva",
                exam_type="Viva",
                duration_minutes=15,
                max_marks=50,
                slot_creation_start=now - timedelta(hours=1),
                slot_creation_end=now + timedelta(hours=2),
                booking_start=now + timedelta(hours=2),
                booking_end=now + timedelta(hours=5),
            )
            db.session.add(exam)
            db.session.commit()
            eid = exam.id

        self._login("admin@emp.local", "admin123")
        csrf = self._get_csrf("/admin/examiners")

        # Cannot assign unapproved or inactive examiner
        unapp_resp = self.client.post(
            f"/admin/examinations/{eid}/assign-examiner",
            data={"csrf_token": csrf, "examiner_id": str(pending_ex.id)},
            follow_redirects=True,
        )
        self.assertEqual(unapp_resp.status_code, 200)
        self.assertIn(b"Only approved and active examiners", unapp_resp.data)

        inact_resp = self.client.post(
            f"/admin/examinations/{eid}/assign-examiner",
            data={"csrf_token": csrf, "examiner_id": str(inactive_ex.id)},
            follow_redirects=True,
        )
        self.assertEqual(inact_resp.status_code, 200)
        self.assertIn(b"Only approved and active examiners", inact_resp.data)

        # Approve pending_ex, reject reject_ex
        self.client.post(f"/admin/examiners/{pending_ex.id}/approve", data={"csrf_token": csrf})
        self.client.post(f"/admin/examiners/{reject_ex.id}/reject", data={"csrf_token": csrf})

        with self.app.app_context():
            self.assertTrue(db.session.get(User, pending_ex.id).is_approved)
            r_user = db.session.get(User, reject_ex.id)
            self.assertFalse(r_user.is_approved)
            self.assertFalse(r_user.is_active)

        # Assign approved examiner succeeds
        assign_ok = self.client.post(
            f"/admin/examinations/{eid}/assign-examiner",
            data={"csrf_token": csrf, "examiner_id": str(pending_ex.id)},
            follow_redirects=False,
        )
        self.assertEqual(assign_ok.status_code, 302)

        # Duplicate assignment rejected
        assign_dup = self.client.post(
            f"/admin/examinations/{eid}/assign-examiner",
            data={"csrf_token": csrf, "examiner_id": str(pending_ex.id)},
            follow_redirects=True,
        )
        self.assertEqual(assign_dup.status_code, 200)
        self.assertIn(b"already assigned", assign_dup.data)

        # Assignment removal blocked once a slot exists for that examiner
        with self.app.app_context():
            assignment = ExaminerAssignment.query.filter_by(examination_id=eid, examiner_id=pending_ex.id).first()
            aid = assignment.id
            slot = ExaminationSlot(
                examination_id=eid,
                examiner_id=pending_ex.id,
                slot_date=date(2026, 12, 20),
                start_time=time(10, 0),
                end_time=time(10, 15),
                max_capacity=2,
                available_seats=2,
            )
            db.session.add(slot)
            db.session.commit()

        rem_blocked = self.client.post(
            f"/admin/assignments/{aid}/remove",
            data={"csrf_token": csrf},
            follow_redirects=True,
        )
        self.assertEqual(rem_blocked.status_code, 200)
        self.assertIn(b"already created slots", rem_blocked.data)
        with self.app.app_context():
            self.assertIsNotNone(db.session.get(ExaminerAssignment, aid))

        # Admin account cannot be deactivated via examiner toggle route
        with self.app.app_context():
            admin_id = User.query.filter_by(role=ROLE_ADMIN).first().id
        admin_toggle = self.client.post(
            f"/admin/examiners/{admin_id}/toggle-active",
            data={"csrf_token": csrf},
            follow_redirects=True,
        )
        self.assertEqual(admin_toggle.status_code, 200)
        self.assertIn(b"not an examiner", admin_toggle.data)
        with self.app.app_context():
            self.assertTrue(db.session.get(User, admin_id).is_active)

    def test_06_rubric_crud_reordering_and_destructive_guards(self):
        examiner = self._create_user("EXM-301", "ex301@emp.test", ROLE_EXAMINER, approved=True)
        student = self._create_user("STU-301", "st301@emp.test", ROLE_STUDENT)

        with self.app.app_context():
            now = local_now()
            course = Course(code="CS401", name="Software Engineering")
            db.session.add(course)
            db.session.flush()
            exam = Examination(
                course_id=course.id,
                title="SE Viva",
                exam_type="Viva",
                duration_minutes=20,
                max_marks=100,
                slot_creation_start=now - timedelta(hours=1),
                slot_creation_end=now + timedelta(hours=2),
                booking_start=now + timedelta(hours=2),
                booking_end=now + timedelta(hours=5),
            )
            db.session.add(exam)
            db.session.commit()
            eid = exam.id

        self._login("admin@emp.local", "admin123")
        csrf = self._get_csrf(f"/admin/examinations/{eid}/rubric")

        # Add criteria
        self.client.post(
            f"/admin/examinations/{eid}/rubric/add",
            data={"csrf_token": csrf, "title": "Design", "max_marks": "50", "weightage": "50"},
        )
        self.client.post(
            f"/admin/examinations/{eid}/rubric/add",
            data={"csrf_token": csrf, "title": "Code", "max_marks": "30", "weightage": "50"},
        )

        with self.app.app_context():
            criteria = RubricCriterion.query.filter_by(examination_id=eid).order_by(RubricCriterion.display_order).all()
            self.assertEqual([c.title for c in criteria], ["Design", "Code"])
            c2_id = criteria[1].id

        # Move second criterion up & edit marks to match 100 total (50 + 50)
        self.client.post(f"/admin/rubric/{c2_id}/move", data={"csrf_token": csrf, "direction": "up"})
        self.client.post(
            f"/admin/rubric/{c2_id}/edit",
            data={"csrf_token": csrf, "title": "Code Quality", "description": "Clean code", "max_marks": "50", "weightage": "50", "display_order": "1"},
        )

        with self.app.app_context():
            exam = db.session.get(Examination, eid)
            ordered = [c.title for c in exam.rubric_criteria]
            self.assertEqual(ordered, ["Code Quality", "Design"])
            self.assertEqual(exam.rubric_total_marks, 100.0)
            self.assertTrue(exam.is_rubric_consistent())

            # Simulate booking + submitted evaluation -> rubric modification & exam deletion must be blocked
            slot = ExaminationSlot(
                examination_id=eid,
                examiner_id=examiner.id,
                slot_date=date(2026, 12, 22),
                start_time=time(11, 0),
                end_time=time(11, 20),
                max_capacity=2,
                available_seats=1,
            )
            db.session.add(slot)
            db.session.flush()
            booking = Booking(
                booking_code="BKG-9001",
                examination_id=eid,
                slot_id=slot.id,
                student_id=student.id,
                status=BOOKING_BOOKED,
            )
            db.session.add(booking)
            db.session.flush()
            ev = Evaluation(
                booking_id=booking.id,
                examiner_id=examiner.id,
                total_marks=80,
                status=EVAL_SUBMITTED,
            )
            db.session.add(ev)
            db.session.commit()

        blocked_add = self.client.post(
            f"/admin/examinations/{eid}/rubric/add",
            data={"csrf_token": csrf, "title": "Extra", "max_marks": "10"},
            follow_redirects=True,
        )
        self.assertEqual(blocked_add.status_code, 200)
        self.assertIn(b"submitted or published", blocked_add.data)

        blocked_del_exam = self.client.post(
            f"/admin/examinations/{eid}/delete",
            data={"csrf_token": csrf},
            follow_redirects=True,
        )
        self.assertEqual(blocked_del_exam.status_code, 200)
        self.assertIn(b"already has slots or bookings", blocked_del_exam.data)
        with self.app.app_context():
            self.assertIsNotNone(db.session.get(Examination, eid))

    def test_07_search_filtering_and_dashboard_live_stats(self):
        self._create_user("STU-401", "s401@emp.test", ROLE_STUDENT)
        ex1 = self._create_user("EXM-401", "e401@emp.test", ROLE_EXAMINER, approved=True, active=True)
        self._create_user("EXM-402", "e402@emp.test", ROLE_EXAMINER, approved=False, active=True)

        with self.app.app_context():
            now = local_now()
            c1 = Course(code="MAD101", name="App Dev I", is_active=True)
            c2 = Course(code="MLF201", name="Machine Learning", is_active=False)
            db.session.add_all([c1, c2])
            db.session.flush()
            exam1 = Examination(
                course_id=c1.id,
                title="MAD Viva Alpha",
                exam_type="Viva",
                duration_minutes=20,
                max_marks=100,
                slot_creation_start=now - timedelta(hours=2),
                slot_creation_end=now - timedelta(hours=1),
                booking_start=now - timedelta(hours=1),
                booking_end=now + timedelta(hours=3),
                status=STATUS_BOOKING_OPEN,
            )
            db.session.add(exam1)
            db.session.flush()
            db.session.add(ExaminerAssignment(examination_id=exam1.id, examiner_id=ex1.id))
            db.session.commit()

        self._login("admin@emp.local", "admin123")

        # Dashboard reflects live stats
        dash = self.client.get("/admin/dashboard")
        self.assertEqual(dash.status_code, 200)
        self.assertIn(b"MAD Viva Alpha", dash.data)

        # Course search & filter
        c_search = self.client.get("/admin/courses?q=MAD101&status=active")
        self.assertIn(b"App Dev I", c_search.data)
        self.assertNotIn(b"Machine Learning", c_search.data)

        # Examination search & filter
        e_search = self.client.get("/admin/examinations?q=Alpha&status=Booking+Open")
        self.assertIn(b"MAD Viva Alpha", e_search.data)

        # Examiner search & approval filter
        ex_search = self.client.get("/admin/examiners?q=EXM-402&approval=pending")
        self.assertIn(b"EXM-402", ex_search.data)
        self.assertNotIn(b"EXM-401", ex_search.data)

        # Assignment search
        a_search = self.client.get("/admin/assignments?q=EXM-401")
        self.assertIn(b"MAD Viva Alpha", a_search.data)


if __name__ == "__main__":
    unittest.main()
