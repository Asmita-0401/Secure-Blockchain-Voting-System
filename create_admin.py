import os
import mysql.connector
from getpass import getpass
from werkzeug.security import generate_password_hash

# Use the same MySQL settings as app.py
DB_CONFIG = {
    "host": os.environ.get("DB_HOST", "localhost"),
    "user": os.environ.get("DB_USER", "root"),
    "password": os.environ.get("DB_PASSWORD", "Skd@0907"),
    "database": os.environ.get("DB_NAME", "aethervote"),
}

def main():
    email = input("Admin email: ").strip()
    password = getpass("Admin password: ")

    if not password:
        print("Password cannot be empty.")
        return

    try:
        conn = mysql.connector.connect(**DB_CONFIG)
        cursor = conn.cursor()

        hashed_password = generate_password_hash(password)

        cursor.execute(
            """
            UPDATE voters
            SET role = 'admin', password_hash = %s
            WHERE email = %s
            """,
            (hashed_password, email)
        )

        if cursor.rowcount == 0:
            print("No voter found with that email.")
            print("Register this email as a voter first.")
        else:
            conn.commit()
            print("Success! This account is now an admin.")

        cursor.close()
        conn.close()

    except mysql.connector.Error as err:
        print("Database error:", err)


if __name__ == "__main__":
    main()