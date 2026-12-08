import datetime as dt
from flask_sqlalchemy import SQLAlchemy

db = SQLAlchemy()

LESSON_TYPES = {
    'lecture': 'Лекция',
    'lab': 'Лабораториялық',
    'practice': 'Практика'
}

WEEKDAYS = {
    1: 'Дүйсенбі',
    2: 'Сейсенбі',
    3: 'Сәрсенбі',
    4: 'Бейсенбі',
    5: 'Жұма',
    6: 'Сенбі',
    7: 'Жексенбі'
}

ASSESSMENT_TYPES = {
    'rk': 'РК',
    'sro': 'СРО',
    'lecture': 'Лекции',
    'practice': 'Практика'
}


class User(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100), nullable=False)
    email = db.Column(db.String(120), unique=True, nullable=False)
    password_hash = db.Column(db.String(255), nullable=False)
    role = db.Column(db.String(20), nullable=False, default='student')

    student = db.relationship(
        'Student', backref='user', uselist=False,
        cascade='all, delete-orphan'
    )
    teacher = db.relationship(
        'Teacher', backref='user', uselist=False,
        cascade='all, delete-orphan'
    )


class Student(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), unique=True)
    name = db.Column(db.String(100), nullable=False)
    email = db.Column(db.String(120), nullable=False)
    phone = db.Column(db.String(30))
    group_name = db.Column(db.String(50))
    subgroup = db.Column(db.Integer, nullable=False, default=1)
    specialty = db.Column(db.String(100))

    grades = db.relationship(
        'Grade', backref='student', cascade='all, delete-orphan'
    )


class Teacher(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), unique=True)
    name = db.Column(db.String(100), nullable=False)
    email = db.Column(db.String(120), nullable=False)
    phone = db.Column(db.String(30))
    department = db.Column(db.String(100))

    lessons = db.relationship('Lesson', backref='teacher')


class Subject(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100), nullable=False)
    credits = db.Column(db.Integer, nullable=False, default=3)

    lessons = db.relationship(
        'Lesson', backref='subject', cascade='all, delete-orphan'
    )


class Lesson(db.Model):
    """Сабақ кестесі: лекция, лабораториялық немесе практика."""
    id = db.Column(db.Integer, primary_key=True)
    subject_id = db.Column(
        db.Integer, db.ForeignKey('subject.id'), nullable=False
    )
    teacher_id = db.Column(db.Integer, db.ForeignKey('teacher.id'))
    lesson_type = db.Column(
        db.String(20), nullable=False, default='lecture'
    )
    group_name = db.Column(db.String(50), nullable=False)
    subgroup = db.Column(db.Integer)
    weekday = db.Column(db.Integer, nullable=False, default=1)
    start_time = db.Column(db.String(5), nullable=False)
    end_time = db.Column(db.String(5), nullable=False)
    room = db.Column(db.String(20))

    grades = db.relationship(
        'Grade', backref='lesson', cascade='all, delete-orphan'
    )

    @property
    def type_label(self):
        return LESSON_TYPES.get(self.lesson_type, self.lesson_type)

    @property
    def weekday_label(self):
        return WEEKDAYS.get(self.weekday, '-')

    @property
    def schedule(self):
        return f'{self.weekday_label}, {self.start_time}-{self.end_time}'

    @property
    def audience_label(self):
        if self.subgroup:
            return f'{self.group_name} / {self.subgroup}-топша'
        return self.group_name

    @property
    def students(self):
        q = Student.query.filter_by(group_name=self.group_name)
        if self.subgroup:
            q = q.filter_by(subgroup=self.subgroup)
        return q.order_by(Student.name).all()


class Grade(db.Model):
    """Күнделікті сабақ бағасы немесе НБ."""
    id = db.Column(db.Integer, primary_key=True)
    student_id = db.Column(
        db.Integer, db.ForeignKey('student.id'), nullable=False
    )
    lesson_id = db.Column(
        db.Integer, db.ForeignKey('lesson.id'), nullable=False
    )
    grade = db.Column(db.Integer)
    absent = db.Column(db.Boolean, nullable=False, default=False)
    date = db.Column(db.Date, nullable=False, default=dt.date.today)

    __table_args__ = (
        db.UniqueConstraint(
            'student_id', 'lesson_id', 'date',
            name='uq_student_lesson_date'
        ),
    )


    @property
    def display(self):
        if self.absent:
            return 'НБ'

        if self.grade is None:
            return '-'

        return str(self.grade)



class SubjectResult(db.Model):
    """Пән бойынша семестрлік қорытынды бағалар."""
    id = db.Column(db.Integer, primary_key=True)
    student_id = db.Column(
        db.Integer, db.ForeignKey('student.id'), nullable=False
    )
    subject_id = db.Column(
        db.Integer, db.ForeignKey('subject.id'), nullable=False
    )

    control1 = db.Column(db.Float)
    rating1 = db.Column(db.Float)
    tk1 = db.Column(db.Float)

    control2 = db.Column(db.Float)
    rating2 = db.Column(db.Float)
    tk2 = db.Column(db.Float)

    total_rating = db.Column(db.Float)
    admission = db.Column(db.Float)
    final_grade = db.Column(db.Float)

    __table_args__ = (
        db.UniqueConstraint(
            'student_id', 'subject_id',
            name='uq_student_subject_result'
        ),
    )


class WeeklyAssessment(db.Model):
    """
    15 апталық журнал.
    Әр студент, сабақ, бағалау түрі және апта үшін жеке жазба.
    """
    id = db.Column(db.Integer, primary_key=True)

    student_id = db.Column(
        db.Integer, db.ForeignKey('student.id'),
        nullable=False, index=True
    )
    subject_id = db.Column(
        db.Integer, db.ForeignKey('subject.id'),
        nullable=False, index=True
    )
    lesson_id = db.Column(
        db.Integer, db.ForeignKey('lesson.id'),
        nullable=False, index=True
    )

    category = db.Column(db.String(20), nullable=False)
    week_number = db.Column(db.Integer, nullable=False)
    score = db.Column(db.Float)
    # Студент осы аптада сабаққа қатыспады ма?
    absent = db.Column(
    db.Boolean,
    nullable=False,
    default=False
)

    updated_by_user_id = db.Column(
        db.Integer, db.ForeignKey('user.id')
    )
    updated_at = db.Column(
        db.DateTime, nullable=False, default=dt.datetime.utcnow,
        onupdate=dt.datetime.utcnow
    )

    student = db.relationship('Student')
    subject = db.relationship('Subject')
    lesson = db.relationship('Lesson')
    updated_by = db.relationship('User')

    __table_args__ = (
        db.UniqueConstraint(
            'student_id', 'lesson_id', 'category', 'week_number',
            name='uq_weekly_student_lesson_category_week'
        ),
        db.CheckConstraint(
            'week_number >= 1 AND week_number <= 15',
            name='ck_weekly_assessment_week'
        ),
        db.CheckConstraint(
            "category IN ('rk', 'sro', 'lecture', 'practice')",
            name='ck_weekly_assessment_category'
        ),
        db.CheckConstraint(
            'score IS NULL OR (score >= 0 AND score <= 100)',
            name='ck_weekly_assessment_score'
        ),
    )


class SystemSetting(db.Model):
    """Настройки системы, которыми управляет администратор."""

    id = db.Column(db.Integer, primary_key=True)

    setting_key = db.Column(
        db.String(100),
        unique=True,
        nullable=False
    )

    setting_value = db.Column(
        db.String(255),
        nullable=False,
        default=''
    )

    updated_at = db.Column(
        db.DateTime,
        nullable=False,
        default=dt.datetime.utcnow,
        onupdate=dt.datetime.utcnow
    )


class Task(db.Model):
    """Студенттерге арналған тапсырмалар."""

    id = db.Column(db.Integer, primary_key=True)

    subject_id = db.Column(
        db.Integer,
        db.ForeignKey('subject.id'),
        nullable=False
    )

    teacher_id = db.Column(
        db.Integer,
        db.ForeignKey('teacher.id')
    )

    group_name = db.Column(
        db.String(50),
        nullable=False
    )

    subgroup = db.Column(db.Integer)

    title = db.Column(
        db.String(150),
        nullable=False
    )

    description = db.Column(db.Text)

    deadline = db.Column(db.DateTime)

    created_at = db.Column(
        db.DateTime,
        nullable=False,
        default=dt.datetime.utcnow
    )

    subject = db.relationship('Subject')
    teacher = db.relationship('Teacher')


    # ==========================================================
# models.py ФАЙЛЫНЫҢ СОҢЫНА ҚОСЫҢЫЗ
# (Task моделі өзгермейді, жаңа кестелер db.create_all() арқылы өзі құрылады)
# ==========================================================

class Submission(db.Model):
    """Студенттің тапсырмаға жауабы."""
    id = db.Column(db.Integer, primary_key=True)

    task_id = db.Column(
        db.Integer, db.ForeignKey('task.id'),
        nullable=False, index=True
    )
    student_id = db.Column(
        db.Integer, db.ForeignKey('student.id'),
        nullable=False, index=True
    )

    text = db.Column(db.Text)
    file_name = db.Column(db.String(255))   # студентке көрінетін атау
    file_path = db.Column(db.String(255))   # сервердегі сақталған атау

    submitted_at = db.Column(
        db.DateTime, nullable=False, default=dt.datetime.now
    )

    score = db.Column(db.Float)
    feedback = db.Column(db.Text)
    graded_at = db.Column(db.DateTime)
    graded_by_user_id = db.Column(db.Integer, db.ForeignKey('user.id'))

    task = db.relationship(
        'Task',
        backref=db.backref('submissions', cascade='all, delete-orphan')
    )
    student = db.relationship(
        'Student',
        backref=db.backref('submissions', cascade='all, delete-orphan')
    )

    __table_args__ = (
        db.UniqueConstraint(
            'task_id', 'student_id', name='uq_submission_task_student'
        ),
        db.CheckConstraint(
            'score IS NULL OR (score >= 0 AND score <= 100)',
            name='ck_submission_score'
        ),
    )

    @property
    def is_graded(self):
        return self.score is not None

    @property
    def is_late(self):
        d = self.task.deadline if self.task else None
        return bool(d and self.submitted_at and self.submitted_at > d)


class Notification(db.Model):
    """Қолданушыға хабарлама (2-қадамда толық қолданылады)."""
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(
        db.Integer, db.ForeignKey('user.id'),
        nullable=False, index=True
    )
    title = db.Column(db.String(150), nullable=False)
    message = db.Column(db.String(500))
    link = db.Column(db.String(255))
    is_read = db.Column(db.Boolean, nullable=False, default=False)
    created_at = db.Column(
        db.DateTime, nullable=False, default=dt.datetime.now
    )

    user = db.relationship(
        'User',
        backref=db.backref('notifications', cascade='all, delete-orphan')
    )

   # Академиялық күнтізбе
class AcademicEvent(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    title = db.Column(db.String(150), nullable=False)
    description = db.Column(db.Text)
    event_date = db.Column(db.Date, nullable=False)
    event_type = db.Column(db.String(50), default='Оқу процесі') 