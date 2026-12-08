import os
import sqlite3

files = [
    "instance/student.db",
    "instance/students.db",
    "instance/students_backup.db"
]

for f in files:
    print("\nБАЗА:", os.path.abspath(f))
    print("ӨЛШЕМІ:", os.path.getsize(f))

    con = sqlite3.connect(f)
    tables = con.execute(
        "SELECT name FROM sqlite_master WHERE type='table'"
    ).fetchall()

    print("КЕСТЕЛЕР:", tables)

    con.close()