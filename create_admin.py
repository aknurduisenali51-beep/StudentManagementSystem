"""Бір рет іске қосыңыз: python create_admin.py
Админ, 6 оқытушы, 3 топ (45 + 40 + 30 студент), 6 пән, лекция/лаб сабақтары және демо бағалар жасайды."""
import random
from datetime import date, timedelta

from werkzeug.security import generate_password_hash

from app import app
from models import db, User, Student, Teacher, Subject, Lesson, Grade

rnd = random.Random(2026)

MALE = ['Арман', 'Бекзат', 'Данияр', 'Ержан', 'Жандос', 'Нұрсұлтан', 'Айдос', 'Асхат',
        'Мирас', 'Темірлан', 'Руслан', 'Алмас', 'Ермек', 'Санжар', 'Талғат', 'Қайрат',
        'Дәулет', 'Нұрлан', 'Әлішер', 'Ержігіт']
FEMALE = ['Дана', 'Айгерім', 'Мөлдір', 'Аружан', 'Томирис', 'Айнұр', 'Динара', 'Жансая',
          'Камила', 'Ләззат', 'Меруерт', 'Назерке', 'Сабина', 'Адема', 'Гүлнұр', 'Үміт']
SURNAMES = ['Ахмет', 'Бекмұрат', 'Серік', 'Қасым', 'Омар', 'Сәрсен', 'Төлеген', 'Мұрат',
            'Жақып', 'Әбіл', 'Ерболат', 'Сапар', 'Тұрар', 'Қуан', 'Оралбай', 'Нұрлыбек',
            'Ибраим', 'Рахым', 'Садық', 'Қайыр']

# (топ, мамандық, студент саны, лаб топшасының көлемі)
GROUPS = [('IT-21', 'Software Engineering', 45, 15),
          ('IT-22', 'Software Engineering', 40, 20),
          ('CS-21', 'Computer Science', 30, 15)]

SUBJECTS = [('Web Development', 5), ('Databases', 4), ('Algorithms', 5),
            ('Python Programming', 4), ('Mathematics', 3), ('English', 3)]

TIMES = [('08:30', '10:00'), ('10:10', '11:40'), ('12:00', '13:30'),
         ('14:00', '15:30'), ('15:40', '17:10')]
SLOTS = [(d, t) for d in range(1, 6) for t in TIMES]


def gen_names(n, used):
    out = []
    while len(out) < n:
        male = rnd.random() < 0.5
        surname = rnd.choice(SURNAMES) + ('ов' if male else 'ова')
        first = rnd.choice(MALE if male else FEMALE)
        patron = rnd.choice(MALE) + ('ұлы' if male else 'қызы')
        full = f'{surname} {first} {patron}'
        if full not in used:
            used.add(full)
            out.append(full)
    return out


with app.app_context():
    db.create_all()

    def ensure_user(role, name, email, pw_hash):
        u = User.query.filter_by(email=email).first()
        if not u:
            u = User(name=name, email=email, role=role, password_hash=pw_hash)
            db.session.add(u)
        return u

    teacher_hash = generate_password_hash('Teacher123!')
    student_hash = generate_password_hash('Student123!')

    ensure_user('admin', 'Administrator', 'admin@sms.kz', generate_password_hash('Admin123!'))

    # ---- оқытушылар
    T_DATA = [('Әлібеков Нұрлан Серікұлы', 'teacher@sms.kz'),
              ('Омарова Айгерім Асқарқызы', 'teacher2@sms.kz'),
              ('Тұрсынов Ержан Бауыржанұлы', 'teacher3@sms.kz'),
              ('Қасымова Жанар Мұратқызы', 'teacher4@sms.kz'),
              ('Нұрмағамбетов Асқар Дәуренұлы', 'teacher5@sms.kz'),
              ('Сатыбалдиева Мөлдір Бақытқызы', 'teacher6@sms.kz')]
    teachers = []
    for name, email in T_DATA:
        u = ensure_user('teacher', name, email, teacher_hash)
        if not u.teacher:
            u.teacher = Teacher(name=name, email=email, department='Информатика')
        teachers.append(u)
    db.session.flush()
    T = [u.teacher for u in teachers]

    if Subject.query.first() is None:
        # ---- студенттер
        used = {'Сәрсенбай Дана Ермекқызы'}
        counter = 2
        for gname, spec, n, sub_size in GROUPS:
            names = gen_names(n - 1 if gname == 'IT-21' else n, used)
            if gname == 'IT-21':
                names = ['Сәрсенбай Дана Ермекқызы'] + names   # демо студент бірінші
            for idx, name in enumerate(names):
                if gname == 'IT-21' and idx == 0:
                    email = 'student@sms.kz'
                else:
                    email = f'student{counter:03d}@sms.kz'
                    counter += 1
                u = User(name=name, email=email, role='student', password_hash=student_hash)
                u.student = Student(name=name, email=email, group_name=gname, specialty=spec,
                                    subgroup=idx // sub_size + 1,
                                    phone=f'+7701{rnd.randint(1000000, 9999999)}')
                db.session.add(u)

        # ---- пәндер
        subj = {}
        for name, credits in SUBJECTS:
            s = Subject(name=name, credits=credits)
            db.session.add(s)
            subj[name] = s
        db.session.flush()

        # пән: (лекция оқытушысы, [лаб оқытушылары топша бойынша])
        PLAN = {
            'Web Development': (T[0], [T[1], T[0], T[1]]),
            'Databases': (T[2], [T[2], T[1], T[2]]),
            'Algorithms': (T[3], [T[3], T[2], T[3]]),
            'Python Programming': (T[1], [T[1], T[3], T[1]]),
            'Mathematics': (T[4], [T[4], T[4], T[4]]),
            'English': (T[5], [T[5], T[5], T[5]]),
        }

        # ---- сабақтар: әр топқа әр пәннен лекция + топшаларға лаб
        for gi, (gname, spec, n, sub_size) in enumerate(GROUPS):
            subs = n // sub_size
            slot_i = gi * 7
            for si, (sname, _) in enumerate(SUBJECTS):
                lec_t, lab_ts = PLAN[sname]
                day, (st, en) = SLOTS[slot_i % len(SLOTS)]
                slot_i += 1
                db.session.add(Lesson(subject_id=subj[sname].id, teacher_id=lec_t.id,
                                      lesson_type='lecture', group_name=gname, subgroup=None,
                                      weekday=day, start_time=st, end_time=en,
                                      room=str(101 + si)))
                for sg in range(1, subs + 1):
                    day, (st, en) = SLOTS[slot_i % len(SLOTS)]
                    slot_i += 1
                    db.session.add(Lesson(subject_id=subj[sname].id,
                                          teacher_id=lab_ts[(sg - 1) % len(lab_ts)].id,
                                          lesson_type='lab', group_name=gname, subgroup=sg,
                                          weekday=day, start_time=st, end_time=en,
                                          room=f'Lab-{si + 1}'))
        db.session.commit()

        # ---- демо бағалар мен НБ (IT-21, Web Development)
        today = date.today()
        web = Subject.query.filter_by(name='Web Development').first()
        for l in Lesson.query.filter_by(subject_id=web.id, group_name='IT-21').all():
            for k in range(4):
                day = today - timedelta(days=(today.isoweekday() - l.weekday) % 7 + 7 * k)
                for s in l.students:
                    if rnd.random() < 0.12:
                        db.session.add(Grade(student_id=s.id, lesson_id=l.id, date=day,
                                             absent=True, grade=None))
                    else:
                        db.session.add(Grade(student_id=s.id, lesson_id=l.id, date=day,
                                             absent=False, grade=rnd.randint(45, 100)))

    db.session.commit()
    print('Дайын!')
    print(' Студенттер:', Student.query.count(), '| Оқытушылар:', Teacher.query.count(),
          '| Пәндер:', Subject.query.count(), '| Сабақтар:', Lesson.query.count())
    print(' admin@sms.kz / Admin123!')
    print(' teacher@sms.kz ... teacher6@sms.kz / Teacher123!')
    print(' student@sms.kz (IT-21), student002@sms.kz ... / Student123!')