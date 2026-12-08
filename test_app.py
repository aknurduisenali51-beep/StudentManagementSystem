import os
import sys
os.environ['DATABASE_URL'] = 'sqlite:///:memory:'
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from datetime import date
import pytest
from werkzeug.security import generate_password_hash
from app import app
from models import db, User, Student, Teacher, Subject, Lesson, Grade

TODAY = date.today().isoformat()


def mk(role, email, name, group='G1', sub=1):
    u = User(name=name, email=email, password_hash=generate_password_hash('123456'), role=role)
    if role == 'student':
        u.student = Student(name=name, email=email, group_name=group, subgroup=sub)
    if role == 'teacher':
        u.teacher = Teacher(name=name, email=email)
    db.session.add(u)
    return u


@pytest.fixture
def client():
    app.config['TESTING'] = True
    with app.app_context():
        db.create_all()
        mk('admin', 'admin@t.kz', 'Admin')
        t1, t2 = mk('teacher', 't1@t.kz', 'Teacher One'), mk('teacher', 't2@t.kz', 'Teacher Two')
        mk('student', 's@t.kz', 'Stud')                               # G1, 1-топша
        mk('student', 's3@t.kz', 'Sub Two', sub=2)                    # G1, 2-топша
        mk('student', 's2@t.kz', 'Other Group Stud', group='G2')
        db.session.flush()
        math = Subject(name='Math', credits=3)
        db.session.add(math)
        db.session.flush()
        db.session.add_all([
            Lesson(subject_id=math.id, teacher_id=t1.teacher.id, lesson_type='lecture',
                   group_name='G1', weekday=1, start_time='09:00', end_time='10:30'),
            Lesson(subject_id=math.id, teacher_id=t2.teacher.id, lesson_type='lab',
                   group_name='G1', weekday=2, start_time='11:00', end_time='12:30'),
            Lesson(subject_id=math.id, teacher_id=t2.teacher.id, lesson_type='practice',
                   group_name='G1', subgroup=2, weekday=3, start_time='11:00', end_time='12:30'),
        ])
        db.session.commit()
        c = app.test_client()
        with c.session_transaction() as s:
            s['_csrf'] = 'tok'
        yield c
        db.session.remove()
        db.drop_all()


def post(c, url, data=None, **kw):
    return c.post(url, data=dict(data or {}, csrf_token='tok'), **kw)


def login(c, email):
    return post(c, '/login', {'email': email, 'password': '123456'}, follow_redirects=True)


def lesson(ltype):
    return Lesson.query.filter_by(lesson_type=ltype).first()


def stud(email='s@t.kz'):
    return User.query.filter_by(email=email).first().student


def journal(c, les, marks=None, day=TODAY, **kw):
    """marks = {student_id: (grade, absent)}"""
    data = {'date': day}
    for sid, (g, absent) in (marks or {}).items():
        if g != '':
            data[f'grade_{sid}'] = g
        if absent:
            data[f'absent_{sid}'] = 'on'
    return post(c, f'/lessons/{les.id}/journal', data, **kw)


def test_guest_redirected(client):
    r = client.get('/lessons')
    assert r.status_code == 302 and '/login' in r.location


def test_csrf_required(client):
    assert client.post('/login', data={'email': 'a', 'password': 'b'}).status_code == 400


def test_register_always_student(client):
    post(client, '/register', {'name': 'New One', 'email': 'n@t.kz', 'password': '123456',
                               'confirm': '123456', 'role': 'admin'})
    assert User.query.filter_by(email='n@t.kz').first().role == 'student'


def test_student_forbidden_pages(client):
    login(client, 's@t.kz')
    for url in ('/students', '/teachers', '/lessons', '/grades', '/subjects'):
        assert client.get(url).status_code == 403


def test_admin_cannot_save_journal_but_can_view(client):
    login(client, 'admin@t.kz')
    l = lesson('lecture')
    assert journal(client, l, {stud().id: ('90', False)}).status_code == 403
    assert client.get(f'/lessons/{l.id}').status_code == 200


def test_teacher_sees_group_list_and_name(client):
    login(client, 't1@t.kz')
    r = client.get(f'/lessons/{lesson("lecture").id}')
    assert b'Teacher One' in r.data and b'Stud' in r.data and b'Sub Two' in r.data
    assert b'Other Group Stud' not in r.data


def test_teacher_cannot_open_foreign_lesson(client):
    login(client, 't1@t.kz')
    l = lesson('lab')
    assert client.get(f'/lessons/{l.id}').status_code == 403
    assert journal(client, l, {stud().id: ('90', False)}).status_code == 403


def test_journal_validation(client):
    login(client, 't1@t.kz')
    l = lesson('lecture')
    sid = stud().id
    r = journal(client, l, {sid: ('150', False)})
    assert '0-100'.encode() in r.data
    r = journal(client, l, {sid: ('abc', False)})
    assert 'сан'.encode() in r.data
    r = journal(client, l, {sid: ('90', False)}, day='2999-01-01', follow_redirects=True)
    assert 'Болашақ'.encode() in r.data
    assert Grade.query.count() == 0


def test_journal_saves_grade_and_nb(client):
    login(client, 't1@t.kz')
    l = lesson('lecture')
    a, b = stud('s@t.kz').id, stud('s3@t.kz').id
    journal(client, l, {a: ('90', False), b: ('', True)})
    assert Grade.query.count() == 2
    ga, gb = Grade.query.filter_by(student_id=a).first(), Grade.query.filter_by(student_id=b).first()
    assert ga.grade == 90 and not ga.absent
    assert gb.absent and gb.grade is None


def test_journal_update_and_clear(client):
    login(client, 't1@t.kz')
    l = lesson('lecture')
    a = stud().id
    journal(client, l, {a: ('90', False)})
    journal(client, l, {a: ('70', False)})
    assert Grade.query.count() == 1 and Grade.query.first().grade == 70
    journal(client, l, {a: ('', True)})
    assert Grade.query.first().absent
    journal(client, l, {})                       # бос қалдырсақ жазба өшеді
    assert Grade.query.count() == 0


def test_other_group_student_ignored(client):
    login(client, 't1@t.kz')
    journal(client, lesson('lecture'), {stud('s2@t.kz').id: ('90', False)})
    assert Grade.query.count() == 0


def test_subgroup_membership(client):
    prac = lesson('practice')
    assert [s.name for s in prac.students] == ['Sub Two']
    login(client, 's@t.kz')                      # 1-топша
    assert client.get(f'/lessons/{prac.id}').status_code == 403
    assert 'Практика'.encode() not in client.get('/my-grades').data
    post(client, '/logout')
    with client.session_transaction() as s:
        s['_csrf'] = 'tok'
    login(client, 's3@t.kz')                     # 2-топша
    assert client.get(f'/lessons/{prac.id}').status_code == 200


def test_edit_delete_grade_and_foreign_teacher(client):
    l = lesson('lecture')
    g = Grade(student_id=stud().id, lesson_id=l.id, grade=80)
    db.session.add(g)
    db.session.commit()
    gid = g.id
    login(client, 't1@t.kz')
    post(client, f'/grades/{gid}/edit', {'grade': 75, 'date': TODAY})
    assert db.session.get(Grade, gid).grade == 75
    post(client, f'/grades/{gid}/edit', {'absent': 'on', 'date': TODAY})
    db.session.expire_all()
    assert db.session.get(Grade, gid).absent is True
    post(client, '/logout')
    with client.session_transaction() as s:
        s['_csrf'] = 'tok'
    login(client, 't2@t.kz')
    assert post(client, f'/grades/{gid}/edit', {'grade': 10, 'date': TODAY}).status_code == 403
    assert post(client, f'/grades/{gid}/delete').status_code == 403


def test_student_sees_lessons_and_nb(client):
    login(client, 's@t.kz')
    r = client.get('/my-grades')
    assert b'Teacher One' in r.data and b'Teacher Two' in r.data


def test_other_group_student_forbidden(client):
    login(client, 's2@t.kz')
    assert client.get(f'/lessons/{lesson("lecture").id}').status_code == 403


def test_statistics_with_only_absences(client):
    l = lesson('lecture')
    db.session.add(Grade(student_id=stud().id, lesson_id=l.id, absent=True, grade=None))
    db.session.commit()
    login(client, 'admin@t.kz')
    assert client.get('/statistics').status_code == 200
    assert client.get('/dashboard').status_code == 200


def test_admin_lesson_validation(client):
    login(client, 'admin@t.kz')
    subj = Subject.query.first()
    r = post(client, '/lessons/add', {'subject_id': subj.id, 'lesson_type': 'lab', 'group_name': 'G1',
                                      'weekday': 1, 'start_time': '12:00', 'end_time': '11:00'})
    assert 'кейін'.encode() in r.data
    assert Lesson.query.count() == 3


def test_student_search_empty(client):
    login(client, 'admin@t.kz')
    assert 'Табылмады'.encode() in client.get('/students?q=zzzz').data