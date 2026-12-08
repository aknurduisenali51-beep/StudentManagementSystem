from sqlalchemy import func
from app import app, db, User, Student

with app.app_context():
    linked = 0
    created = 0

    for user in User.query.filter_by(role="student").all():
        student = Student.query.filter_by(user_id=user.id).first()

        if student is None:
            student = Student.query.filter(
                func.lower(Student.email) == user.email.lower()
            ).first()

            if student is not None:
                student.user_id = user.id
                linked += 1
            else:
                db.session.add(Student(
                    user_id=user.id,
                    name=user.name,
                    email=user.email
                ))
                created += 1

    db.session.commit()
    print(f"Байланыстырылды: {linked}, жаңа студент жазбасы: {created}")