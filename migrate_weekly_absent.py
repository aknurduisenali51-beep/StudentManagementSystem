from app import app, db

with app.app_context():
    columns = db.session.execute(
        db.text("PRAGMA table_info(weekly_assessment)")
    ).fetchall()

    column_names = [column[1] for column in columns]

    if 'absent' not in column_names:
        db.session.execute(
            db.text("""
                ALTER TABLE weekly_assessment
                ADD COLUMN absent BOOLEAN NOT NULL DEFAULT 0
            """)
        )
        db.session.commit()
        print("absent бағаны сәтті қосылды!")
    else:
        print("absent бағаны бұрыннан бар.")