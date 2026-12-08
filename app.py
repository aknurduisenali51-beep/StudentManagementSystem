import calendar
import datetime as dt
import os
import re

from datetime import date, datetime
from functools import wraps
from secrets import token_hex

from flask import (
    Flask, render_template, request, redirect,
    url_for, session, flash, abort
)
from sqlalchemy import func, or_
from werkzeug.security import generate_password_hash, check_password_hash

from models import (
    db, User, Student, Teacher, Subject, Lesson,
    Grade, SubjectResult, WeeklyAssessment,
    SystemSetting, Task, AcademicEvent,
    Submission, Notification,
    LESSON_TYPES, WEEKDAYS, ASSESSMENT_TYPES
)

app = Flask(__name__)

EMAIL_RE = re.compile(
    r'^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$'
)

PHONE_RE = re.compile(
    r'^\+?[0-9\s()\-]{7,20}$'
)

TIME_RE = re.compile(
    r'^(?:[01]\d|2[0-3]):[0-5]\d$'
)

os.makedirs(app.instance_path, exist_ok=True)

app.config.update(
    SECRET_KEY=os.environ.get(
        'SECRET_KEY',
        'dev-secret-change-me'
    ),
   SQLALCHEMY_DATABASE_URI='sqlite:///' + os.path.join(
    app.instance_path,
    'student.db'
),
    SQLALCHEMY_TRACK_MODIFICATIONS=False,
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE='Lax',
)

db.init_app(app)

# Ескерту:
# Ескі students.db құрылымын тексеріп, миграция жасағаннан
# кейін ғана db.create_all() іске қосылады.
# ==========================================================
# РАСЧЁТ СЕМЕСТРОВОГО РЕЙТИНГА
# ==========================================================

def calculate_weighted_rating(weekly_scores, sro, rk):
    """
    ТК = 40% недельных оценок + 30% СРО + 30% РК.
    Если хотя бы один компонент отсутствует, ТК не рассчитывается.
    """

    if not weekly_scores or sro is None or rk is None:
        return None

    weekly_avg = sum(weekly_scores) / len(weekly_scores)

    return round(
        weekly_avg * 0.40 +
        sro * 0.30 +
        rk * 0.30,
        2
    )


def calculate_subject_result(result):
    """
    TK1 және TK2 орташа рейтингін есептейді.
    """

    if result.tk1 is not None and result.tk2 is not None:
        result.total_rating = round(
            (result.tk1 + result.tk2) / 2, 2
        )
    else:
        result.total_rating = None

    # Қорытынды бағаны автоматты есептеу
    if result.total_rating is not None:
        result.final_grade = result.total_rating
    else:
        result.final_grade = None

    return result

ASSESSMENT_FIELDS = [
    'control1', 'rating1', 'tk1',
    'control2', 'rating2', 'tk2',
    'total_rating', 'admission', 'final_grade'
]

app.jinja_env.globals.update(
    LESSON_TYPES=LESSON_TYPES,
    WEEKDAYS=WEEKDAYS,
    ASSESSMENT_TYPES=ASSESSMENT_TYPES
)




# ==========================================================
# CSRF ҚАУІПСІЗДІГІ
# ==========================================================

def csrf_token():
    if '_csrf' not in session:
        session['_csrf'] = token_hex(16)
    return session['_csrf']


app.jinja_env.globals['csrf_token'] = csrf_token



@app.before_request
def set_default_language():
    if session.get('language') not in ('ru', 'kz', 'en'):
        session['language'] = 'ru'
def csrf_protect():
    if request.method == 'POST':
        sent = request.form.get('csrf_token', '')
        if not sent or sent != session.get('_csrf'):
            abort(400)


# ==========================================================
# РӨЛЬДЕРДІ ТЕКСЕРУ
# ==========================================================

def role_required(*roles):
    def decorator(f):
        @wraps(f)
        def wrapper(*args, **kwargs):
            if 'user_id' not in session:
                flash('Алдымен жүйеге кіріңіз', 'warning')
                return redirect(url_for('login'))

            if roles and session.get('role') not in roles:
                abort(403)

            return f(*args, **kwargs)
        return wrapper
    return decorator


def current_user():
    user_id = session.get('user_id')

    if user_id is None:
        return None

    return db.session.get(User, user_id)


def current_student():
    user = current_user()

    if user is None or user.role != 'student':
        abort(403)

    student = Student.query.filter_by(
        user_id=user.id
    ).first()

    if student is None:
        abort(403)

    return student


def own_grade_or_403(grade_id):
    grade = db.session.get(Grade, grade_id)

    if grade is None:
        abort(404)

    teacher = current_teacher()

    if teacher is None:
        abort(403)

    if grade.lesson is None:
        abort(404)

    if grade.lesson.teacher_id != teacher.id:
        abort(403)

    return grade


def set_grades_locked(locked):
    setting = SystemSetting.query.filter_by(
        setting_key='grades_locked'
    ).first()

    if setting is None:
        setting = SystemSetting(
            setting_key='grades_locked',
            setting_value='1' if locked else '0'
        )
        db.session.add(setting)
    else:
        setting.setting_value = '1' if locked else '0'

    db.session.commit()
def own_lesson_or_403(lesson_id):
    lesson = db.session.get(Lesson, lesson_id)

    if lesson is None:
        abort(404)

    user = current_user()

    if user is None:
        abort(403)

    if user.role == 'teacher':
        teacher = Teacher.query.filter_by(user_id=user.id).first()

        if teacher is None or lesson.teacher_id != teacher.id:
            abort(403)

    return lesson

def current_teacher():
    user = current_user()

    if user is None:
        return None

    return Teacher.query.filter_by(user_id=user.id).first()

def grades_are_locked():
    setting = SystemSetting.query.filter_by(
        setting_key='grades_locked'
    ).first()

    if setting is None:
        return False

    return setting.setting_value == '1'


def is_week_locked(week):
    setting = SystemSetting.query.filter_by(
        setting_key=f'journal_week_{week}_locked'
    ).first()
    return setting is not None and setting.setting_value == '1'


def set_week_locked(week, locked):
    key = f'journal_week_{week}_locked'

    setting = SystemSetting.query.filter_by(
        setting_key=key
    ).first()

    if setting is None:
        setting = SystemSetting(
            setting_key=key,
            setting_value='1' if locked else '0'
        )
        db.session.add(setting)
    else:
        setting.setting_value = '1' if locked else '0'

    db.session.commit()

# ==========================================================
# ҚАТЕ БЕТТЕРІ
# ==========================================================

@app.route('/admin/journal-lock/<int:week>', methods=['POST'])
@role_required('admin')
def toggle_journal_week(week):
    if week < 1 or week > 15:
        abort(404)

    locked = is_week_locked(week)
    set_week_locked(week, not locked)

    if locked:
        flash(f'{week}-неделя снова открыта.', 'success')
    else:
        flash(f'{week}-неделя закрыта для редактирования.', 'warning')

    return redirect(request.referrer or url_for('dashboard'))


@app.route('/lessons/<int:id>/journal/save-all', methods=['POST'])
@role_required('teacher')
def save_unified_journal(id):
    lesson = own_lesson_or_403(id)

    if grades_are_locked():
        flash('Администратор заблокировал оценки.', 'warning')
        return redirect(url_for('lesson_detail', id=id))

    category = (
        'lecture'
        if lesson.lesson_type == 'lecture'
        else 'practice'
    )

    students = sorted(lesson.students, key=lambda s: s.name)[:20]

    plan = []
    errors = []

    # Проверяем оценки и отметки НБ
    for student in students:
        for week in range(1, 16):
            raw = request.form.get(
                f'week_{student.id}_{week}', ''
            ).strip()

            absent = (
                request.form.get(
                    f'absent_{student.id}_{week}'
                ) == '1'
            )

            if is_week_locked(week):
                continue

            score = None

            if raw != '':
                try:
                    score = float(raw.replace(',', '.'))
                except ValueError:
                    errors.append(
                        f'{student.name}, неделя {week}: неверная оценка.'
                    )
                    continue

                if not 0 <= score <= 100:
                    errors.append(
                        f'{student.name}, неделя {week}: '
                        'оценка должна быть от 0 до 100.'
                    )
                    continue

            # Сохраняем, если есть балл или НБ
            if score is not None or absent:
                plan.append(('week', student, week, score, absent))

        for field in ('control1', 'rating1', 'control2', 'rating2'):
            raw = request.form.get(
                f'{field}_{student.id}', ''
            ).strip()

            if raw == '':
                continue

            try:
                score = float(raw.replace(',', '.'))
            except ValueError:
                errors.append(
                    f'{student.name}: неверное значение {field}.'
                )
                continue

            if not 0 <= score <= 100:
                errors.append(
                    f'{student.name}: оценка должна быть от 0 до 100.'
                )
                continue

            plan.append((field, student, None, score, False))

    if errors:
        flash_all(errors)
        return redirect(url_for('lesson_detail', id=id))

    try:
        for kind, student, week, score, absent in plan:
            if kind == 'week':
                record = WeeklyAssessment.query.filter_by(
                    student_id=student.id,
                    lesson_id=lesson.id,
                    category=category,
                    week_number=week
                ).first()

                if record is None:
                    record = WeeklyAssessment(
                        student_id=student.id,
                        subject_id=lesson.subject_id,
                        lesson_id=lesson.id,
                        category=category,
                        week_number=week,
                        updated_by_user_id=session['user_id']
                    )
                    db.session.add(record)

                record.score = score
                record.absent = absent
                record.updated_by_user_id = session['user_id']

            else:
                result = SubjectResult.query.filter_by(
                    student_id=student.id,
                    subject_id=lesson.subject_id
                ).first()

                if result is None:
                    result = SubjectResult(
                        student_id=student.id,
                        subject_id=lesson.subject_id
                    )
                    db.session.add(result)

                setattr(result, kind, score)

        db.session.flush()

        # Пересчитываем ТК и общий рейтинг только для первых 20 студентов
        for student in students:
            result = SubjectResult.query.filter_by(
                student_id=student.id,
                subject_id=lesson.subject_id
            ).first()

            if result is None:
                continue

            records = WeeklyAssessment.query.filter(
                WeeklyAssessment.student_id == student.id,
                WeeklyAssessment.subject_id == lesson.subject_id,
                WeeklyAssessment.category.in_(['lecture', 'practice'])
            ).all()

            by_week = {}

            for record in records:
                by_week.setdefault(record.week_number, {})
                by_week[record.week_number][record.category] = (
                    float(record.score)
                    if record.score is not None else None
                )

            weeks = {}

            for week in range(1, 16):
                values = by_week.get(week, {})
                value = values.get('lecture')

                if value is None:
                    value = values.get('practice')

                weeks[week] = value

            first_period = [
                weeks[w] for w in range(1, 9)
                if weeks.get(w) is not None
            ]

            second_period = [
                weeks[w] for w in range(9, 16)
                if weeks.get(w) is not None
            ]

            result.tk1 = calculate_weighted_rating(
                first_period,
                result.control1,
                result.rating1
            )

            result.tk2 = calculate_weighted_rating(
                second_period,
                result.control2,
                result.rating2
            )

            calculate_subject_result(result)

            if result.total_rating is not None and result.admission is not None:
                result.final_grade = round(
                    (result.total_rating + float(result.admission)) / 2,
                    2
                )

        db.session.commit()
        flash('Общий журнал успешно сохранён!', 'success')

    except Exception:
        db.session.rollback()
        app.logger.exception('Ошибка сохранения общего журнала')
        flash('Не удалось сохранить оценки.', 'danger')

    return redirect(url_for('lesson_detail', id=id))


@app.errorhandler(400)
@app.errorhandler(403)
@app.errorhandler(404)
def error_page(e):
    msgs = {
        400: 'Қате сұраныс (қауіпсіздік токені жарамсыз)',
        403: 'Бұл бетке рұқсатыңыз жоқ',
        404: 'Бет табылмады'
    }

    return render_template(
        'error.html',
        code=e.code,
        message=msgs.get(e.code, '')
    ), e.code


# ==========================================================
# ВАЛИДАЦИЯ
# ==========================================================

def to_int(v):
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


def check_person(
    f,
    user_id=None,
    password_required=True,
    with_subgroup=False
):
    errors = []

    name = f.get('name', '').strip()
    email = f.get('email', '').strip().lower()
    pw = f.get('password', '')
    phone = f.get('phone', '').strip()

    if len(name) < 2:
        errors.append('Аты-жөні кемінде 2 таңба болуы керек')

    if not EMAIL_RE.match(email):
        errors.append('Email форматы қате')
    else:
        u = User.query.filter_by(email=email).first()
        if u and u.id != user_id:
            errors.append('Бұл email бұрын тіркелген')

    if (password_required or pw) and len(pw) < 6:
        errors.append('Пароль кемінде 6 таңба болуы керек')

    if phone and not PHONE_RE.match(phone):
        errors.append('Телефон нөмірінің форматы қате')

    if with_subgroup:
        raw = f.get('subgroup', '').strip()
        if raw and (
            to_int(raw) is None or not 1 <= to_int(raw) <= 10
        ):
            errors.append('Топша 1-10 аралығындағы сан болуы керек')

    return errors


def get_subgroup(f):
    return to_int(f.get('subgroup', '').strip()) or 1


def parse_grade(raw):
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return None, 'Баға бүтін сан болуы керек'

    if not 0 <= value <= 100:
        return None, 'Баға 0-100 аралығында болуы керек'

    return value, None


def parse_date(raw):
    try:
        d = datetime.strptime(
            raw or '', '%Y-%m-%d'
        ).date()
    except ValueError:
        return None, 'Күннің форматы қате'

    if d > date.today():
        return None, 'Болашақ күнге баға қоюға болмайды'

    return d, None


def flash_all(errors):
    for e in errors[:5]:
        flash(e, 'danger')

    if len(errors) > 5:
        flash(f'...және тағы {len(errors) - 5} қате', 'danger')


def student_in_lesson(s, lesson):
    return (
        s.group_name == lesson.group_name
        and (
            not lesson.subgroup
            or s.subgroup == lesson.subgroup
        )
    )


def lessons_for_student(s):
    if not s.group_name:
        return []

    return Lesson.query.filter(
        Lesson.group_name == s.group_name,
        or_(
            Lesson.subgroup.is_(None),
            Lesson.subgroup == s.subgroup
        )
    ).all()


# ==========================================================
# БАСТЫ БЕТ
# ==========================================================

# ==========================================================
# БАСТЫ БЕТ — UNIVERSITY PORTAL
# ==========================================================

@app.route('/')
def index():
    news = [
        {
            'category': 'Университет',
            'date': '24.11.2026',
            'title': 'Добро пожаловать в университетский портал',
            'description': 'Все основные учебные сервисы теперь доступны в единой информационной системе.'
        },
        {
            'category': 'Объявление',
            'date': '24.11.2026',
            'title': 'Информация об учебном процессе',
            'description': 'Следите за расписанием занятий, результатами контроля и академической успеваемостью.'
        },
        {
            'category': 'Образование',
            'date': '24.11.2026',
            'title': 'Электронный журнал',
            'description': 'Просматривайте текущие оценки, рейтинги и результаты по дисциплинам.'
        }
    ]

    return render_template('home.html', news=news)


# ==========================================================
# ТІРКЕЛУ
# ==========================================================

@app.route('/register', methods=['GET', 'POST'])
def register():
    if 'user_id' in session:
        return redirect(url_for('dashboard'))

    if request.method == 'POST':
        f = request.form
        errors = check_person(f)

        if f.get('password') != f.get('confirm'):
            errors.append('Парольдер сәйкес емес')

        if errors:
            flash_all(errors)
        else:
            user = User(
                name=f['name'].strip(),
                email=f['email'].strip().lower(),
                password_hash=generate_password_hash(
                    f['password']
                ),
                role='student'
            )

            user.student = Student(
                name=user.name,
                email=user.email,
                phone=f.get('phone', '').strip(),
                group_name=f.get('group_name', '').strip(),
                specialty=f.get('specialty', '').strip()
            )

            db.session.add(user)
            db.session.commit()

            flash(
                'Тіркелу сәтті өтті. Енді кіріңіз.',
                'success'
            )
            return redirect(url_for('login'))

    return render_template(
        'register.html',
        form=request.form
    )


# ==========================================================
# КІРУ
# ==========================================================

@app.route('/login', methods=['GET', 'POST'])
def login():
    if 'user_id' in session:
        return redirect(url_for('dashboard'))

    if request.method == 'POST':
        email = request.form.get('email', '').strip().lower()
        password = request.form.get('password', '')

        user = User.query.filter_by(email=email).first()

        if user and check_password_hash(user.password_hash, password):
            selected_language = session.get('language', 'ru')

            session.clear()
            session['language'] = selected_language
            session['user_id'] = user.id
            session['role'] = user.role
            session['name'] = user.name

            csrf_token()

            return redirect(url_for('dashboard'))

        flash('Email немесе пароль қате', 'danger')

    return render_template('login.html')


# ==========================================================
# LANGUAGE SWITCHER — RU / KZ / EN
# ==========================================================

@app.route('/set-language', methods=['POST'])
def set_language():
    language = request.form.get('language', 'ru')

    if language not in ('ru', 'kz', 'en'):
        language = 'ru'

    session['language'] = language

    return redirect(request.referrer or url_for('index'))



# ==========================================================
# ШЫҒУ
# ==========================================================

@app.route('/logout', methods=['POST'])
def logout():
    session.clear()
    return redirect(url_for('login'))


# ==========================================================
# DASHBOARD
# ==========================================================

@app.route('/dashboard')
@role_required()
def dashboard():
    role = session['role']
    today = date.today().isoweekday()
    today_lessons = []

    news = [
        {
            'category': 'Университет',
            'date': '24.11.2026',
            'title': 'Добро пожаловать в университетский портал',
            'description': 'Все основные учебные сервисы доступны в единой информационной системе.'
        },
        {
            'category': 'Объявление',
            'date': '24.11.2026',
            'title': 'Информация об учебном процессе',
            'description': 'Следите за расписанием занятий, результатами контроля и академической успеваемостью.'
        },
        {
            'category': 'Образование',
            'date': '24.11.2026',
            'title': 'Электронный журнал',
            'description': 'Просматривайте текущие оценки, рейтинги и результаты по дисциплинам.'
        }
    ]

    if role == 'admin':
        stats = {
            'Студенттер': Student.query.count(),
            'Оқытушылар': Teacher.query.count(),
            'Пәндер': Subject.query.count(),
            'Сабақтар': Lesson.query.count(),
            'Бағалар': Grade.query.filter_by(absent=False).count()
        }

        avg = db.session.query(
            func.avg(Grade.grade)
        ).filter(
            Grade.absent.is_(False)
        ).scalar()

    elif role == 'teacher':
        t = current_teacher()

        base = (
            db.session.query(Grade)
            .join(Lesson, Grade.lesson_id == Lesson.id)
            .filter(Lesson.teacher_id == t.id)
        )

        stats = {
            'Менің сабақтарым': len(t.lessons),
            'Топтар': len({l.group_name for l in t.lessons}),
            'Қойылған бағалар': base.filter(
                Grade.absent.is_(False)
            ).count()
        }

        avg = (
            db.session.query(func.avg(Grade.grade))
            .select_from(Grade)
            .join(Lesson, Grade.lesson_id == Lesson.id)
            .filter(
                Lesson.teacher_id == t.id,
                Grade.absent.is_(False)
            ).scalar()
        )

        today_lessons = sorted(
            [l for l in t.lessons if l.weekday == today],
            key=lambda l: l.start_time
        )

    else:
        s = current_student()
        my_lessons = lessons_for_student(s)

        today_lessons = sorted(
            [l for l in my_lessons if l.weekday == today],
            key=lambda l: l.start_time
        )

        avg = db.session.query(
            func.avg(Grade.grade)
        ).filter(
            Grade.student_id == s.id,
            Grade.absent.is_(False)
        ).scalar()

        return render_template(
            'student_portal.html',
            student=s,
            my_lessons=my_lessons,
            today_lessons=today_lessons,
            avg=avg,
            grades_count=Grade.query.filter_by(
                student_id=s.id,
                absent=False
            ).count(),
            absence_count=Grade.query.filter_by(
                student_id=s.id,
                absent=True
            ).count()
        )


    return render_template(
        'dashboard.html',
        stats=stats,
        avg=avg,
        today_lessons=today_lessons,
        news=news
    )



# ==========================================================
# СТУДЕНТТЕР
# ==========================================================

@app.route('/students')
@role_required('admin', 'teacher')
def students():
    q = Student.query

    search = request.args.get('q', '').strip()
    group = request.args.get('group', '').strip()
    specialty = request.args.get('specialty', '').strip()

    if search:
        q = q.filter(
            Student.name.ilike(f'%{search}%')
        )

    if group:
        q = q.filter(Student.group_name == group)

    if specialty:
        q = q.filter(Student.specialty == specialty)

    groups = [
        g[0] for g in db.session.query(
            Student.group_name
        ).distinct().order_by(Student.group_name)
        if g[0]
    ]

    specs = [
        g[0] for g in db.session.query(
            Student.specialty
        ).distinct().order_by(Student.specialty)
        if g[0]
    ]

    return render_template(
        'students.html',
        students=q.order_by(
            Student.group_name,
            Student.name
        ).all(),
        groups=groups,
        specs=specs,
        search=search,
        group=group,
        specialty=specialty
    )


@app.route('/students/add', methods=['GET', 'POST'])
@role_required('admin')
def add_student():
    if request.method == 'POST':
        f = request.form
        errors = check_person(f, with_subgroup=True)

        if errors:
            flash_all(errors)
        else:
            user = User(
                name=f['name'].strip(),
                email=f['email'].strip().lower(),
                password_hash=generate_password_hash(
                    f['password']
                ),
                role='student'
            )

            user.student = Student(
                name=user.name,
                email=user.email,
                phone=f.get('phone', '').strip(),
                group_name=f.get('group_name', '').strip(),
                subgroup=get_subgroup(f),
                specialty=f.get('specialty', '').strip()
            )

            db.session.add(user)
            db.session.commit()

            flash('Студент қосылды', 'success')
            return redirect(url_for('students'))

    return render_template(
        'student_form.html',
        student=None,
        form=request.form
    )


@app.route('/students/<int:id>/edit', methods=['GET', 'POST'])
@role_required('admin')
def edit_student(id):
    s = db.session.get(Student, id) or abort(404)

    if request.method == 'POST':
        f = request.form

        errors = check_person(
            f,
            user_id=s.user_id,
            password_required=False,
            with_subgroup=True
        )

        if errors:
            flash_all(errors)
        else:
            s.name = s.user.name = f['name'].strip()
            s.email = s.user.email = f['email'].strip().lower()
            s.phone = f.get('phone', '').strip()
            s.group_name = f.get('group_name', '').strip()
            s.subgroup = get_subgroup(f)
            s.specialty = f.get('specialty', '').strip()

            if f.get('password'):
                s.user.password_hash = generate_password_hash(
                    f['password']
                )

            db.session.commit()
            flash('Студент жаңартылды', 'success')

            return redirect(url_for('students'))

    return render_template(
        'student_form.html',
        student=s,
        form=request.form
    )


@app.route('/students/<int:id>/delete', methods=['POST'])
@role_required('admin')
def delete_student(id):
    s = db.session.get(Student, id) or abort(404)

    SubjectResult.query.filter_by(
        student_id=s.id
    ).delete(synchronize_session=False)

    db.session.delete(s.user)
    db.session.commit()

    flash('Студент өшірілді', 'success')
    return redirect(url_for('students'))


# ==========================================================
# ОҚЫТУШЫЛАР
# ==========================================================

@app.route('/teachers')
@role_required('admin')
def teachers():
    return render_template(
        'teachers.html',
        teachers=Teacher.query.order_by(
            Teacher.name
        ).all()
    )


@app.route('/teachers/add', methods=['GET', 'POST'])
@role_required('admin')
def add_teacher():
    if request.method == 'POST':
        f = request.form
        errors = check_person(f)

        if errors:
            flash_all(errors)
        else:
            user = User(
                name=f['name'].strip(),
                email=f['email'].strip().lower(),
                password_hash=generate_password_hash(
                    f['password']
                ),
                role='teacher'
            )

            user.teacher = Teacher(
                name=user.name,
                email=user.email,
                phone=f.get('phone', '').strip(),
                department=f.get('department', '').strip()
            )

            db.session.add(user)
            db.session.commit()

            flash('Оқытушы қосылды', 'success')
            return redirect(url_for('teachers'))

    return render_template(
        'teacher_form.html',
        teacher=None,
        form=request.form
    )


@app.route('/teachers/<int:id>/edit', methods=['GET', 'POST'])
@role_required('admin')
def edit_teacher(id):
    t = db.session.get(Teacher, id) or abort(404)

    if request.method == 'POST':
        f = request.form

        errors = check_person(
            f,
            user_id=t.user_id,
            password_required=False
        )

        if errors:
            flash_all(errors)
        else:
            t.name = t.user.name = f['name'].strip()
            t.email = t.user.email = f['email'].strip().lower()
            t.phone = f.get('phone', '').strip()
            t.department = f.get('department', '').strip()

            if f.get('password'):
                t.user.password_hash = generate_password_hash(
                    f['password']
                )

            db.session.commit()
            flash('Оқытушы жаңартылды', 'success')

            return redirect(url_for('teachers'))

    return render_template(
        'teacher_form.html',
        teacher=t,
        form=request.form
    )


@app.route('/teachers/<int:id>/delete', methods=['POST'])
@role_required('admin')
def delete_teacher(id):
    t = db.session.get(Teacher, id) or abort(404)

    db.session.delete(t.user)
    db.session.commit()

    flash('Оқытушы өшірілді', 'success')
    return redirect(url_for('teachers'))


# ==========================================================
# ПӘНДЕР
# ==========================================================

def validate_subject(f):
    errors = []

    if len(f.get('name', '').strip()) < 2:
        errors.append(
            'Пән атауы кемінде 2 таңба болуы керек'
        )

    c = to_int(f.get('credits'))

    if c is None or not 1 <= c <= 30:
        errors.append(
            'Кредит саны 1-30 аралығындағы бүтін сан болуы керек'
        )

    return errors


@app.route('/subjects')
@role_required('admin')
def subjects():
    return render_template(
        'subjects.html',
        subjects=Subject.query.order_by(
            Subject.name
        ).all()
    )


@app.route('/subjects/add', methods=['GET', 'POST'])
@role_required('admin')
def add_subject():
    if request.method == 'POST':
        f = request.form
        errors = validate_subject(f)

        if errors:
            flash_all(errors)
        else:
            db.session.add(
                Subject(
                    name=f['name'].strip(),
                    credits=int(f['credits'])
                )
            )
            db.session.commit()

            flash('Пән қосылды', 'success')
            return redirect(url_for('subjects'))

    return render_template(
        'subject_form.html',
        subject=None,
        form=request.form
    )


@app.route('/subjects/<int:id>/edit', methods=['GET', 'POST'])
@role_required('admin')
def edit_subject(id):
    s = db.session.get(Subject, id) or abort(404)

    if request.method == 'POST':
        f = request.form
        errors = validate_subject(f)

        if errors:
            flash_all(errors)
        else:
            s.name = f['name'].strip()
            s.credits = int(f['credits'])

            db.session.commit()
            flash('Пән жаңартылды', 'success')

            return redirect(url_for('subjects'))

    return render_template(
        'subject_form.html',
        subject=s,
        form=request.form
    )


@app.route('/subjects/<int:id>/delete', methods=['POST'])
@role_required('admin')
def delete_subject(id):
    s = db.session.get(Subject, id) or abort(404)

    SubjectResult.query.filter_by(
        subject_id=s.id
    ).delete(synchronize_session=False)

    db.session.delete(s)
    db.session.commit()

    flash('Пән өшірілді', 'success')
    return redirect(url_for('subjects'))


# ==========================================================
# САБАҚТАРДЫ БАСҚАРУ
# ==========================================================

def validate_lesson(f):
    errors = []

    if not db.session.get(
        Subject, to_int(f.get('subject_id')) or 0
    ):
        errors.append('Пәнді таңдаңыз')

    if f.get('lesson_type') not in LESSON_TYPES:
        errors.append('Сабақ түрін таңдаңыз')

    tid = f.get('teacher_id', '')

    if tid and not db.session.get(
        Teacher, to_int(tid) or 0
    ):
        errors.append('Оқытушы табылмады')

    group = f.get('group_name', '').strip()

    if not group or len(group) > 50:
        errors.append('Топты көрсетіңіз')

    sg = f.get('subgroup', '').strip()

    if sg and (
        to_int(sg) is None
        or not 1 <= to_int(sg) <= 10
    ):
        errors.append(
            'Топша 1-10 аралығында болуы керек'
        )

    if to_int(f.get('weekday')) not in WEEKDAYS:
        errors.append('Апта күнін таңдаңыз')

    st = f.get('start_time', '')
    en = f.get('end_time', '')

    if not TIME_RE.match(st) or not TIME_RE.match(en):
        errors.append('Уақыт форматы HH:MM болуы керек')
    elif en <= st:
        errors.append(
            'Аяқталу уақыты басталу уақытынан кейін болуы керек'
        )

    if len(f.get('room', '').strip()) > 20:
        errors.append('Кабинет атауы тым ұзын')

    return errors


def fill_lesson(l, f):
    l.subject_id = int(f['subject_id'])
    l.lesson_type = f['lesson_type']
    l.teacher_id = to_int(f.get('teacher_id'))
    l.group_name = f['group_name'].strip()
    l.subgroup = to_int(
        f.get('subgroup', '').strip()
    ) or None
    l.weekday = int(f['weekday'])
    l.start_time = f['start_time']
    l.end_time = f['end_time']
    l.room = f.get('room', '').strip()


def lesson_form_data():
    groups = sorted(
        {
            g[0]
            for g in db.session.query(
                Student.group_name
            ).distinct()
            if g[0]
        }
        |
        {
            g[0]
            for g in db.session.query(
                Lesson.group_name
            ).distinct()
            if g[0]
        }
    )

    return dict(
        subjects=Subject.query.order_by(
            Subject.name
        ).all(),
        teachers=Teacher.query.order_by(
            Teacher.name
        ).all(),
        groups=groups
    )


@app.route('/lessons')
@role_required('admin', 'teacher', 'student')
def lessons():
    role = session['role']
    q = Lesson.query

    group = request.args.get('group', '').strip()
    ltype = request.args.get('lesson_type', '').strip()

    # Мұғалімнің сабақтары
    if role == 'teacher':
        teacher = Teacher.query.filter_by(
            user_id=current_user().id
        ).first()

        if teacher is None:
            abort(403)

        q = q.filter(Lesson.teacher_id == teacher.id)

    # Студенттің сабақтары
    elif role == 'student':
        student = current_student()

        if student is None or not student.group_name:
            items = []
        else:
            q = q.filter(
                Lesson.group_name == student.group_name,
                or_(
                    Lesson.subgroup.is_(None),
                    Lesson.subgroup == student.subgroup
                )
            )

            items = q.order_by(
                Lesson.weekday,
                Lesson.start_time
            ).all()

    # Администратор мен мұғалімге фильтр
    if role != 'student':
        if group:
            q = q.filter(Lesson.group_name == group)

        if ltype in LESSON_TYPES:
            q = q.filter(
                Lesson.lesson_type == ltype
            )

        items = q.order_by(
            Lesson.weekday,
            Lesson.start_time
        ).all()

    # Топтар тізімі
    if role == 'admin':
        source = Lesson.query.all()

    elif role == 'teacher':
        source = teacher.lessons

    else:
        source = items

    groups = sorted({
        lesson.group_name
        for lesson in source
        if lesson.group_name
    })

    return render_template(
        'lessons.html',
        lessons=items,
        groups=groups,
        group=group,
        ltype=ltype,
        role=role,
        LESSON_TYPES=LESSON_TYPES
    )




@app.route('/lessons/add', methods=['GET', 'POST'])
@role_required('admin')
def add_lesson():
    if request.method == 'POST':
        errors = validate_lesson(request.form)

        if errors:
            flash_all(errors)
        else:
            l = Lesson()
            fill_lesson(l, request.form)

            db.session.add(l)
            db.session.commit()

            flash('Сабақ қосылды', 'success')
            return redirect(url_for('lessons'))

    return render_template(
        'lesson_form.html',
        lesson=None,
        form=request.form,
        **lesson_form_data()
    )


@app.route('/lessons/<int:id>/edit', methods=['GET', 'POST'])
@role_required('admin')
def edit_lesson(id):
    l = db.session.get(Lesson, id) or abort(404)

    if request.method == 'POST':
        errors = validate_lesson(request.form)

        if errors:
            flash_all(errors)
        else:
            fill_lesson(l, request.form)
            db.session.commit()

            flash('Сабақ жаңартылды', 'success')
            return redirect(url_for('lessons'))

    return render_template(
        'lesson_form.html',
        lesson=l,
        form=request.form,
        **lesson_form_data()
    )


@app.route('/lessons/<int:id>/delete', methods=['POST'])
@role_required('admin')
def delete_lesson(id):
    l = db.session.get(Lesson, id) or abort(404)

    db.session.delete(l)
    db.session.commit()

    flash('Сабақ өшірілді', 'success')
    return redirect(url_for('lessons'))


# ==========================================================
# СЕМЕСТРЛІК ҮЛГЕРІМ БАҒАЛАРЫ
# ==========================================================

@app.route('/lessons/<int:id>/assessments/save', methods=['POST'])
@role_required('teacher')
def save_assessments(id):
    if grades_are_locked():
        flash(
            'Администратор заблокировал выставление оценок.',
            'warning'
        )
        return redirect(
            request.referrer or url_for('dashboard')
        )

    lesson = own_lesson_or_403(id)
    plan = []

    # 1. Бағаларды тексеру
    for student in lesson.students:
        values = {}

        for field in ASSESSMENT_FIELDS:
            raw = request.form.get(
                f'{field}_{student.id}', ''
            ).strip()

            if raw == '':
                values[field] = None
                continue

            try:
                number = float(raw)
            except ValueError:
                flash(
                    f'{student.name}: баға сан болуы керек.',
                    'danger'
                )
                return redirect(
                    url_for('lesson_detail', id=id)
                )

            if not 0 <= number <= 100:
                flash(
                    f'{student.name}: баға 0-100 аралығында болуы керек.',
                    'danger'
                )
                return redirect(
                    url_for('lesson_detail', id=id)
                )

            values[field] = number

        plan.append((student, values))

    # 2. Бағаларды дерекқорға сақтау
    try:
        for student, values in plan:
            result = SubjectResult.query.filter_by(
                student_id=student.id,
                subject_id=lesson.subject_id
            ).first()

            if result is None:
                result = SubjectResult(
                    student_id=student.id,
                    subject_id=lesson.subject_id
                )
                db.session.add(result)

            for field, value in values.items():
                setattr(result, field, value)

            # TK1 және TK2 бойынша есептеу
            calculate_subject_result(result)

        db.session.commit()

        flash(
            'Семестрлік бағалар сәтті сақталды!',
            'success'
        )

    except Exception:
        db.session.rollback()
        app.logger.exception(
            'Үлгерім бағаларын сақтау қатесі'
        )
        flash(
            'Бағаларды сақтау кезінде қате пайда болды.',
            'danger'
        )

    return redirect(
        url_for('lesson_detail', id=id)
    )



@app.route(
    '/lessons/<int:id>/weekly-assessments/save',
    methods=['POST']
)
@role_required('teacher')
def save_weekly_assessments(id):
    if grades_are_locked():
        flash('Администратор заблокировал выставление оценок.', 'warning')
        return redirect(request.referrer or url_for('dashboard'))

    lesson = own_lesson_or_403(id)
    category = request.form.get('category', '').strip()

    if category not in ASSESSMENT_TYPES:
        abort(400)

    plan = []
    errors = []

    for student in lesson.students:
        for week in range(1, 16):
            field = f'score_{student.id}_{week}'
            raw = request.form.get(field, '').strip()

            if raw == '':
                continue

            try:
                score = float(raw)
            except ValueError:
                errors.append(
                    f'{student.name}: {week}-апта бағасы сан болуы керек'
                )
                continue

            if not 0 <= score <= 100:
                errors.append(
                    f'{student.name}: {week}-апта бағасы 0-100 аралығында болуы керек'
                )
                continue

            plan.append((student, week, score))

    if errors:
        flash_all(errors)
        return redirect(url_for('lesson_detail', id=id))

    try:
        for student, week, score in plan:
            record = WeeklyAssessment.query.filter_by(
                student_id=student.id,
                lesson_id=lesson.id,
                category=category,
                week_number=week
            ).first()

            if record:
                record.score = score
                record.updated_by_user_id = session['user_id']
            else:
                db.session.add(
                    WeeklyAssessment(
                        student_id=student.id,
                        subject_id=lesson.subject_id,
                        lesson_id=lesson.id,
                        category=category,
                        week_number=week,
                        score=score,
                        updated_by_user_id=session['user_id']
                    )
                )

        db.session.commit()
        flash(
            f'{ASSESSMENT_TYPES[category]} бағалары сақталды',
            'success'
        )

    except Exception:
        db.session.rollback()
        app.logger.exception('15 апталық журналды сақтау қатесі')
        flash('Бағаларды сақтау кезінде қате шықты', 'danger')

    return redirect(url_for('lesson_detail', id=id))

# ==========================================================
# САБАҚТЫҢ ІШКІ БЕТІ ЖӘНЕ ЖУРНАЛ
# ==========================================================
@app.route('/lessons/<int:id>')
@role_required('admin', 'teacher', 'student')
def lesson_detail(id):
    lesson = db.session.get(Lesson, id)

    if lesson is None:
        abort(404)

    day_raw = request.args.get('date', '')

    if day_raw:
        day, error = parse_date(day_raw)

        if error:
            flash(error, 'warning')
            day = date.today()
    else:
        day = date.today()

    return lesson_page(lesson, day)


def lesson_page(lesson, day, form=None):
    role = session['role']
    group_students = lesson.students

    # Студенттерді рөл бойынша көрсету
    if role == 'teacher':
        teacher = current_teacher()

        if teacher is None or lesson.teacher_id != teacher.id:
            abort(403)

        # Мұғалімге алғашқы 20 студент қана көрсетіледі
        students = sorted(
            group_students,
            key=lambda s: s.name
        )[:20]

    elif role == 'student':
        me = current_student()

        if not student_in_lesson(me, lesson):
            abort(403)

        students = [me]

    else:
        students = group_students

    student_ids = [s.id for s in students]

    # ==========================================
    # СЕМЕСТРЛІК НӘТИЖЕЛЕР
    # ==========================================

    results = {}

    if student_ids:
        records = SubjectResult.query.filter(
            SubjectResult.subject_id == lesson.subject_id,
            SubjectResult.student_id.in_(student_ids)
        ).all()

        results = {
            r.student_id: r
            for r in records
        }

    # ==========================================
    # КҮНДІК БАҒАЛАР
    # ==========================================

    journal = Grade.query.filter_by(
        lesson_id=lesson.id
    ).order_by(
        Grade.date.asc()
    ).all()

    dates = sorted({
        g.date for g in journal
    })

    if day not in dates:
        dates.append(day)

    dates.sort()

    journal_cells = {
        (g.student_id, g.date.isoformat()): g
        for g in journal
    }

    # ==========================================
    # АПТАЛЫҚ БАҒАЛАР
    # ==========================================

    category = (
        'lecture'
        if lesson.lesson_type == 'lecture'
        else 'practice'
    )

    weekly_records = []

    if student_ids:
        weekly_records = WeeklyAssessment.query.filter(
            WeeklyAssessment.lesson_id == lesson.id,
            WeeklyAssessment.student_id.in_(student_ids),
            WeeklyAssessment.category == category
        ).all()

    # Студент бойынша апталық жазбаларды дайындау
    weekly_records_by_student = {}

    for record in weekly_records:
        weekly_records_by_student.setdefault(
            record.student_id, {}
        )

        weekly_records_by_student[record.student_id][
            record.week_number
        ] = record

    # Апталық бағалар
    weekly_cells = {
        (r.student_id, r.category, r.week_number): r.score
        for r in weekly_records
    }

    # ==========================================
    # ЖУРНАЛ ЖОЛДАРЫ ЖӘНЕ ТК ЕСЕПТЕУ
    # ==========================================

    journal_rows = {}

    for student in students:
        result = results.get(student.id)
        weeks = {}

        for week in range(1, 16):
            score = weekly_cells.get(
                (student.id, category, week)
            )

            weeks[week] = (
                round(float(score), 2)
                if score is not None
                else None
            )

        sro1 = result.control1 if result else None
        rk1 = result.rating1 if result else None

        sro2 = result.control2 if result else None
        rk2 = result.rating2 if result else None

        # Бірінші рейтинг: 1–8 апта
        tk1 = calculate_weighted_rating(
            [
                weeks[w]
                for w in range(1, 9)
                if weeks.get(w) is not None
            ],
            sro1,
            rk1
        )

        # Екінші рейтинг: 9–15 апта
        tk2 = calculate_weighted_rating(
            [
                weeks[w]
                for w in range(9, 16)
                if weeks.get(w) is not None
            ],
            sro2,
            rk2
        )

        total_rating = None

        if tk1 is not None and tk2 is not None:
            total_rating = round(
                (tk1 + tk2) / 2,
                2
            )

        journal_rows[student.id] = {
            'weeks': weeks,
            'sro1': sro1,
            'rk1': rk1,
            'tk1': tk1,
            'sro2': sro2,
            'rk2': rk2,
            'tk2': tk2,
            'total_rating': total_rating,
            'session': result.admission if result else None,
            'final_grade': result.final_grade if result else None
        }

    # ==========================================
    # БЕТТІ ШЫҒАРУ
    # ==========================================

    return render_template(
        'lesson_detail.html',
        lesson=lesson,
        students=students,
        group_students=group_students,
        weekly_records_by_student=weekly_records_by_student,
        results=results,
        journal=journal,
        journal_dates=dates,
        journal_cells=journal_cells,
        weekly_cells=weekly_cells,
        journal_rows=journal_rows,
        week_locks={
            week: is_week_locked(week)
            for week in range(1, 16)
        },
        assessment_types=ASSESSMENT_TYPES,
        day=day,
        getattr=getattr,
        today=date.today().isoformat(),
        form=form
    )



# ==========================================================
# КҮНДІК БАҒАЛАР МЕН НБ САҚТАУ
# ==========================================================

@app.route('/lessons/<int:id>/attendance/save', methods=['POST'])
@role_required('teacher')
def save_attendance_matrix(id):
    lesson = own_lesson_or_403(id)
    if grades_are_locked():
        flash('Администратор заблокировал изменение оценок.', 'warning')
        return redirect(request.referrer or url_for('dashboard'))

    errors = []
    plan = []

    dates = request.form.getlist('dates')

    if not dates:
        flash('Алдымен сабақ күнін қосыңыз.', 'warning')
        return redirect(url_for('lesson_detail', id=id))

    # Күндерді тексеру
    parsed_dates = []

    for raw_date in dates:
        d, err = parse_date(raw_date)

        if err:
            errors.append(err)
        else:
            parsed_dates.append((raw_date, d))

    if errors:
        flash_all(errors)
        return redirect(url_for('lesson_detail', id=id))

    # Барлық студенттердің бағаларын тексеру
    for student in lesson.students:
        for raw_date, d in parsed_dates:

            absent = request.form.get(
                f'absent_{student.id}_{raw_date}'
            ) == 'on'

            raw_grade = request.form.get(
                f'grade_{student.id}_{raw_date}', ''
            ).strip()

            if absent:
                plan.append(
                    (student.id, d, True, None)
                )

            elif raw_grade:
                value, err = parse_grade(raw_grade)

                if err:
                    errors.append(
                        f'{student.name}, {raw_date}: {err}'
                    )
                else:
                    plan.append(
                        (student.id, d, False, value)
                    )

            else:
                # Бос ұяшық бұрынғы бағаны өшірмейді
                continue

    if errors:
        flash_all(errors)
        return redirect(url_for('lesson_detail', id=id))

    try:
        for student_id, d, absent, value in plan:
            record = Grade.query.filter_by(
                student_id=student_id,
                lesson_id=id,
                date=d
            ).first()

            if record:
                record.absent = absent
                record.grade = value
            else:
                db.session.add(
                    Grade(
                        student_id=student_id,
                        lesson_id=id,
                        date=d,
                        absent=absent,
                        grade=value
                    )
                )

        db.session.commit()
        flash(
            'Күндік бағалар мен НБ сәтті сақталды!',
            'success'
        )

    except Exception:
        db.session.rollback()
        app.logger.exception(
            'Күндік журналды сақтау қатесі'
        )
        flash(
            'Бағаларды сақтау кезінде қате пайда болды.',
            'danger'
        )

    return redirect(url_for('lesson_detail', id=id))


# ==========================================================
# ЕСКІ ЖУРНАЛ: БІР КҮНГЕ БАҒА ЖӘНЕ НБ
# ==========================================================

@app.route('/lessons/<int:id>/journal', methods=['POST'])
@role_required('teacher')
def save_journal(id):
    lesson = own_lesson_or_403(id)
    f = request.form
    if grades_are_locked():
        flash('Администратор заблокировал изменение оценок.', 'warning')
        return redirect(request.referrer or url_for('dashboard'))

    day, err = parse_date(f.get('date'))

    if err:
        flash(err, 'danger')
        return redirect(
            url_for('lesson_detail', id=id)
        )

    existing = {
        g.student_id: g
        for g in Grade.query.filter_by(
            lesson_id=id,
            date=day
        )
    }

    errors = []
    plan = []

    for s in lesson.students:
        absent = f.get(f'absent_{s.id}') is not None
        raw = f.get(f'grade_{s.id}', '').strip()

        if absent:
            plan.append((s, True, None))

        elif raw:
            value, e = parse_grade(raw)

            if e:
                errors.append(f'{s.name}: {e}')
            else:
                plan.append((s, False, value))

        else:
            plan.append((s, None, None))

    if errors:
        flash_all(errors)
        return lesson_page(lesson, day, form=f)

    saved = 0

    for s, absent, value in plan:
        g = existing.get(s.id)

        if absent is None:
            if g:
                db.session.delete(g)
            continue

        if g:
            g.absent = absent
            g.grade = value
        else:
            db.session.add(
                Grade(
                    student_id=s.id,
                    lesson_id=id,
                    date=day,
                    absent=absent,
                    grade=value
                )
            )

        saved += 1

    db.session.commit()

    flash(
        f'Журнал сақталды ({day.strftime("%d.%m.%Y")}): {saved} студент',
        'success'
    )

    return redirect(
        url_for(
            'lesson_detail',
            id=id,
            date=day.isoformat()
        )
    )


# ==========================================================
# БАҒАЛАР ТІЗІМІ
# ==========================================================

@app.route('/grades')
@role_required('admin', 'teacher')
def grades():
    q = (
        db.session.query(Grade)
        .join(Student, Grade.student_id == Student.id)
        .join(Lesson, Grade.lesson_id == Lesson.id)
        .join(Subject, Lesson.subject_id == Subject.id)
    )

    if session['role'] == 'teacher':
        user = current_user()
        t = Teacher.query.filter_by(user_id=user.id).first()

        q = q.filter(
            Lesson.teacher_id == t.id
        )

        subject_list = sorted(
            {l.subject for l in t.lessons},
            key=lambda s: s.name
        )
    else:
        subject_list = Subject.query.order_by(
            Subject.name
        ).all()

    search = request.args.get('q', '').strip()
    subject_id = request.args.get(
        'subject_id', type=int
    )
    ltype = request.args.get(
        'lesson_type', ''
    ).strip()

    if search:
        q = q.filter(
            Student.name.ilike(f'%{search}%')
        )

    if subject_id:
        q = q.filter(
            Lesson.subject_id == subject_id
        )

    if ltype in LESSON_TYPES:
        q = q.filter(
            Lesson.lesson_type == ltype
        )

    return render_template(
        'grades.html',
        grades=q.order_by(
            Grade.date.desc(),
            Student.name
        ).limit(500).all(),
        subjects=subject_list,
        search=search,
        subject_id=subject_id,
        ltype=ltype
    )


# ==========================================================
# ЕСКІ БАҒАНЫ ӨЗГЕРТУ
# ==========================================================

@app.route('/grades/<int:id>/edit', methods=['GET', 'POST'])
@role_required('teacher')
def edit_grade(id):
    g = own_grade_or_403(id)
    if grades_are_locked():
        flash('Администратор заблокировал изменение оценок.', 'warning')
        return redirect(request.referrer or url_for('dashboard'))
    if request.method == 'POST':
        f = request.form
    
        errors = []

        absent = f.get('absent') is not None
        value = None

        if not absent:
            value, err = parse_grade(
                f.get('grade')
            )

            if err:
                errors.append(err)

        d, err = parse_date(f.get('date'))

        if err:
            errors.append(err)

        if not errors:
            dup = Grade.query.filter_by(
                student_id=g.student_id,
                lesson_id=g.lesson_id,
                date=d
            ).first()

            if dup and dup.id != g.id:
                errors.append(
                    'Бұл күні жазба бұрыннан бар'
                )

        if errors:
            flash_all(errors)
        else:
            g.grade = value
            g.absent = absent
            g.date = d

            db.session.commit()

            flash('Жазба өзгертілді', 'success')

            return redirect(
                url_for(
                    'lesson_detail',
                    id=g.lesson_id,
                    date=d.isoformat()
                )
            )

    return render_template(
        'grade_form.html',
        grade=g,
        form=request.form,
        today=date.today().isoformat()
    )


@app.route('/grades/<int:id>/delete', methods=['POST'])
@role_required('teacher')
def delete_grade(id):
    g = own_grade_or_403(id)

    if grades_are_locked():
        flash(
            'Администратор заблокировал изменение оценок.',
            'warning'
        )
        return redirect(url_for('grades'))

    db.session.delete(g)
    db.session.commit()

    flash('Жазба өшірілді', 'success')

    return redirect(url_for('grades'))


# ==========================================================
# СТУДЕНТТІҢ БАҒАЛАРЫ
# ==========================================================

# ==========================================================
# ЖУРНАЛ ТЕКУЩЕЙ УСПЕВАЕМОСТИ СТУДЕНТА
# ==========================================================

@app.route('/my-grades')
@role_required('student')
def my_grades():
    s = current_student()

    lessons_ = sorted(
        lessons_for_student(s),
        key=lambda l: (
            l.subject.name if l.subject else '',
            l.lesson_type
        )
    )

    # Студенттің күнделікті бағалары
    grades = Grade.query.filter_by(
        student_id=s.id
    ).order_by(Grade.date.asc()).all()

    by_lesson = {}

    for grade in grades:
        by_lesson.setdefault(grade.lesson_id, []).append(grade)

    # Семестрлік нәтижелер
    subject_results = SubjectResult.query.filter_by(
        student_id=s.id
    ).all()

    results_by_subject = {
        result.subject_id: result
        for result in subject_results
    }

    # 15 апталық бағалар
    weekly_records = WeeklyAssessment.query.filter_by(
        student_id=s.id
    ).all()

    weekly_cells = {
        (record.lesson_id, record.category, record.week_number): record.score
        for record in weekly_records
    }

    # Бір пән бойынша апталық бағаларды жинау
    subject_weeks = {}

    for record in weekly_records:
        if record.category not in ('lecture', 'practice'):
            continue

        subject_weeks.setdefault(record.subject_id, {})

        current = subject_weeks[record.subject_id].get(
            record.week_number
        )

        # Лекция бағасына басымдық береміз
        if current is None or record.category == 'lecture':
            subject_weeks[record.subject_id][record.week_number] = record.score

    journal_rows = []

    for lesson in lessons_:
        result = results_by_subject.get(lesson.subject_id)

        # Осы сабақтың 15 апталық бағалары
        weeks = {}

        for week in range(1, 16):
            score = weekly_cells.get(
                (lesson.id, 'lecture', week)
            )

            if score is None:
                score = weekly_cells.get(
                    (lesson.id, 'practice', week)
                )

            weeks[week] = score

        # Пән бойынша жалпы апталық бағалар
        all_weeks = subject_weeks.get(
            lesson.subject_id, {}
        )

        # СРО және РК
        sro1 = result.control1 if result else None
        rk1 = result.rating1 if result else None
        sro2 = result.control2 if result else None
        rk2 = result.rating2 if result else None

        # ТК1 және ТК2
        tk1 = (
            result.tk1
            if result and result.tk1 is not None
            else calculate_weighted_rating(
                [
                    all_weeks.get(w)
                    for w in range(1, 9)
                    if all_weeks.get(w) is not None
                ],
                sro1,
                rk1
            )
        )

        tk2 = (
            result.tk2
            if result and result.tk2 is not None
            else calculate_weighted_rating(
                [
                    all_weeks.get(w)
                    for w in range(9, 16)
                    if all_weeks.get(w) is not None
                ],
                sro2,
                rk2
            )
        )

        total_rating = (
            result.total_rating
            if result and result.total_rating is not None
            else (
                round((tk1 + tk2) / 2, 2)
                if tk1 is not None and tk2 is not None
                else None
            )
        )

        journal_rows.append({
            'lesson': lesson,
            'grades': by_lesson.get(lesson.id, []),
            'weeks': weeks,
            'sro1': sro1,
            'rk1': rk1,
            'tk1': tk1,
            'sro2': sro2,
            'rk2': rk2,
            'tk2': tk2,
            'total_rating': total_rating,
            'admission': result.admission if result else None,
            'final_grade': result.final_grade if result else None
        })

    avg = db.session.query(
        func.avg(Grade.grade)
    ).filter(
        Grade.student_id == s.id,
        Grade.absent.is_(False)
    ).scalar()

    total_nb = Grade.query.filter_by(
        student_id=s.id,
        absent=True
    ).count()

    return render_template(
        'student_current_journal.html',
        student=s,
        journal_rows=journal_rows,
        avg=avg,
        total_nb=total_nb
    )


# ==========================================================
# СТАТИСТИКА
# ==========================================================

@app.route('/statistics')
@role_required('admin', 'teacher')
def statistics():
    subj_q = (
        db.session.query(
            Subject.name,
            func.avg(Grade.grade),
            func.count(Grade.id)
        )
        .select_from(Grade)
        .join(Lesson, Grade.lesson_id == Lesson.id)
        .join(Subject, Lesson.subject_id == Subject.id)
        .filter(Grade.absent.is_(False))
    )

    stud_q = (
        db.session.query(
            Student.name,
            Student.group_name,
            func.avg(Grade.grade)
        )
        .select_from(Grade)
        .join(Student, Grade.student_id == Student.id)
        .join(Lesson, Grade.lesson_id == Lesson.id)
        .filter(Grade.absent.is_(False))
    )

    if session['role'] == 'teacher':
        tid = current_teacher().id

        subj_q = subj_q.filter(
            Lesson.teacher_id == tid
        )

        stud_q = stud_q.filter(
            Lesson.teacher_id == tid
        )

    subj_stats = subj_q.group_by(
        Subject.id
    ).order_by(
        func.avg(Grade.grade).desc()
    ).all()

    stud_stats = stud_q.group_by(
        Student.id
    ).order_by(
        func.avg(Grade.grade).desc()
    ).all()

    return render_template(
        'statistics.html',
        subj_stats=subj_stats,
        top=stud_stats[:5],
        low=list(reversed(stud_stats[-5:]))
    )


# ==========================================================
# ПРОФИЛЬ
# ==========================================================


@app.route('/profile', methods=['GET', 'POST'])
@role_required()
def profile():
    user = current_user()

    # Қолданушы базадан табылмаса
    if user is None:
        session.clear()
        flash('Аккаунт табылмады. Қайта кіріңіз.', 'warning')
        return redirect(url_for('login'))

    # Студент немесе оқытушы профилін алу
    obj = user.student or user.teacher

    if request.method == 'POST':
        f = request.form

        if f.get('action') == 'password':
            if not check_password_hash(
                user.password_hash,
                f.get('old_password', '')
            ):
                flash('Ескі пароль қате', 'danger')

            elif len(f.get('new_password', '')) < 6:
                flash(
                    'Жаңа пароль кемінде 6 таңба болуы керек',
                    'danger'
                )

            elif f.get('new_password') != f.get('confirm'):
                flash('Парольдер сәйкес емес', 'danger')

            else:
                user.password_hash = generate_password_hash(
                    f['new_password']
                )
                db.session.commit()
                flash('Пароль өзгертілді', 'success')

        else:
            name = f.get('name', '').strip()
            phone = f.get('phone', '').strip()

            if len(name) < 2:
                flash(
                    'Аты-жөні кемінде 2 таңба болуы керек',
                    'danger'
                )

            elif phone and not PHONE_RE.match(phone):
                flash(
                    'Телефон нөмірінің форматы қате',
                    'danger'
                )

            else:
                user.name = name

                if obj:
                    obj.name = name
                    obj.phone = phone

                db.session.commit()
                session['name'] = name

                flash('Профиль жаңартылды', 'success')

        return redirect(url_for('profile'))

    return render_template(
        'profile.html',
        user=user,
        obj=obj
    )


@app.route('/admin/grades-lock', methods=['POST'])
@role_required('admin')
def toggle_grades_lock():
    locked = grades_are_locked()
    set_grades_locked(not locked)

    if locked:
        flash('Преподавателям разрешено выставлять оценки.', 'success')
    else:
        flash('Выставление оценок преподавателями заблокировано.', 'warning')

    return redirect(url_for('dashboard'))

# ==========================================
# СТУДЕНТКЕ АРНАЛҒАН ҚОСЫМША БӨЛІМДЕР

@app.route('/student/calendar')
@role_required('student')
def student_calendar():
    student = current_student()

    today = dt.date.today()
    weeks = calendar.monthcalendar(today.year, today.month)

    month_names = [
        'Январь', 'Февраль', 'Март', 'Апрель',
        'Май', 'Июнь', 'Июль', 'Август',
        'Сентябрь', 'Октябрь', 'Ноябрь', 'Декабрь'
    ]

    events = AcademicEvent.query.filter(
        AcademicEvent.event_date >= today.replace(day=1)
    ).order_by(AcademicEvent.event_date).all()

    return render_template(
        'student/calendar.html',
        student=student,
        weeks=weeks,
        today=today,
        month_name=month_names[today.month - 1],
        year=today.year,
        events=events
    )


# 2. Индивидуальный учебный план

@app.route('/student/study-plan')
@role_required('student')
def student_study_plan():
    student = current_student()

    lessons = lessons_for_student(student)
    subjects = {}

    for lesson in lessons:
        subject = lesson.subject

        if subject and subject.id not in subjects:
            subjects[subject.id] = {
                'name': subject.name,
                'credits': subject.credits,
                'teacher': lesson.teacher.name if lesson.teacher else None
            }

    study_plan = sorted(
        subjects.values(),
        key=lambda item: item['name']
    )

    total_credits = sum(
        item['credits'] for item in study_plan
    )

    return render_template(
        'student/study_plan.html',
        student=student,
        subjects=study_plan,
        total_credits=total_credits
    )


# 3. Задания
@app.route('/student/tasks')
@role_required('student')
def student_tasks():
    student = current_student()

    all_tasks = Task.query.filter_by(
        group_name=student.group_name
    ).all()

    tasks = [
        task for task in all_tasks
        if task.subgroup is None
        or task.subgroup == student.subgroup
    ]

    tasks.sort(
        key=lambda task: (
            task.deadline is None,
            task.deadline or dt.datetime.max
        )
    )

    return render_template(
        'student/tasks.html',
        student=student,
        tasks=tasks
    )


# 4. Транскрипт
@app.route('/student/transcript')
@role_required('student')
def student_transcript():
    student = current_student()

    subject_results = SubjectResult.query.filter_by(
        student_id=student.id
    ).all()

    results = []

    for item in subject_results:
        subject = Subject.query.get(item.subject_id)

        if subject:
            results.append({
                'name': subject.name,
                'credits': subject.credits or 0,
                'tk1': item.tk1,
                'tk2': item.tk2,
                'final_grade': item.final_grade
            })

    results.sort(key=lambda item: item['name'])

    return render_template(
        'student/transcript.html',
        results=results
    )


# 5. Интегральный GPA

@app.route('/student/gpa')
@role_required('student')
def student_gpa():
    student = current_student()

    subject_results = SubjectResult.query.filter_by(
        student_id=student.id
    ).all()

    def grade_to_gpa(grade):
        if grade >= 95:
            return 4.00
        elif grade >= 90:
            return 3.67
        elif grade >= 85:
            return 3.33
        elif grade >= 80:
            return 3.00
        elif grade >= 75:
            return 2.67
        elif grade >= 70:
            return 2.33
        elif grade >= 65:
            return 2.00
        elif grade >= 60:
            return 1.67
        elif grade >= 55:
            return 1.33
        elif grade >= 50:
            return 1.00
        return 0.00

    results = []
    total_points = 0
    total_credits = 0

    for result in subject_results:
        if result.final_grade is None:
            continue

        grade = float(result.final_grade)

        if not 0 <= grade <= 100:
            continue

        subject = db.session.get(Subject, result.subject_id)

        if subject is None:
            continue

        credits = subject.credits or 0
        grade_point = grade_to_gpa(grade)

        results.append({
            'name': subject.name,
            'credits': credits,
            'final_grade': grade,
            'grade_point': grade_point
        })

        total_points += grade_point * credits
        total_credits += credits

    gpa = (
        round(total_points / total_credits, 2)
        if total_credits > 0 else None
    )

    return render_template(
        'student/gpa.html',
        student=student,
        gpa=gpa,
        results=results,
        total_credits=total_credits,
        completed_subjects=len(results)
    )



# ==========================================================
# СЕРВЕРДІ ІСКЕ ҚОСУ
# ==========================================================

if __name__ == '__main__':
    with app.app_context():
        db.create_all()

    app.run(debug=True)