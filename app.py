"""
AetherVote - secure digital voting platform.

Authentication and voter pages backed by a local MySQL database
(database: `aethervote`, main table: `voters`).
"""

import os
from datetime import datetime
from functools import wraps

from blockchain.vote import submit_vote

import base64

from blockchain import w3, contract, ADMIN_ACCOUNT

from datetime import timedelta

import cv2
import numpy as np

import mysql.connector
from flask import (
    Flask,
    g,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
from mysql.connector import pooling
from werkzeug.security import check_password_hash, generate_password_hash


COSINE_THRESHOLD = 0.6

# Face recognition engine (YuNet + SFace) is imported lazily so the app can
# start even if the ONNX models are temporarily unavailable.
_face_engine = None



def get_face_engine():
    """Lazily build and cache the FaceEngine (loads ONNX models once)."""
    global _face_engine

    if _face_engine is None:
        from face_engine import FaceEngine
        _face_engine = FaceEngine()
        _face_engine.COSINE_THRESHOLD = COSINE_THRESHOLD

    return _face_engine, COSINE_THRESHOLD



app = Flask(__name__)
app.secret_key = os.environ.get(
    "SECRET_KEY", "replace-this-with-a-random-secret-key"
)
app.permanent_session_lifetime = timedelta(days=30)

FACE_DATA_DIR = os.path.join(app.root_path, "face_data")
os.makedirs(FACE_DATA_DIR, exist_ok=True)

# =========================
# DATABASE (MySQL, pooled)
# =========================

DB_CONFIG = {
    "host": os.environ.get("DB_HOST", "localhost"),
    "user": os.environ.get("DB_USER", "root"),
    "password": os.environ.get("DB_PASSWORD", "Skd@0907"),
    "database": os.environ.get("DB_NAME", "aethervote"),
}

_pool = None


def get_pool():
    """Lazily create the MySQL connection pool (one pool per process)."""
    global _pool
    if _pool is None:
        _pool = pooling.MySQLConnectionPool(
            pool_name="aethervote", pool_size=5, **DB_CONFIG
        )
    return _pool


def get_db():
    """Return the request-scoped MySQL connection."""
    if "db_conn" not in g:
        g.db_conn = get_pool().get_connection()
    return g.db_conn


app.extensions["aethervote_get_db"] = get_db


@app.teardown_appcontext
def close_db(exception=None):
    conn = g.pop("db_conn", None)
    if conn is not None and conn.is_connected():
        conn.close()



def ensure_schema():
    """
    Idempotently create missing tables/columns
    and seed elections when necessary.
    """
    conn = get_pool().get_connection()

    try:
        cur = conn.cursor()

        # =========================
        # VOTERS TABLE
        # =========================

        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS voters (
                id INT AUTO_INCREMENT PRIMARY KEY,
                first_name VARCHAR(100) NOT NULL,
                last_name VARCHAR(100) NOT NULL,
                student_id VARCHAR(50) NOT NULL UNIQUE,
                email VARCHAR(255) NOT NULL UNIQUE,
                password_hash VARCHAR(255) NOT NULL,
                role ENUM('voter','admin') NOT NULL DEFAULT 'voter',
                created_at TIMESTAMP NULL DEFAULT CURRENT_TIMESTAMP
            )
            """
        )

        cur.execute("""
    CREATE TABLE IF NOT EXISTS candidates (
        id INT AUTO_INCREMENT PRIMARY KEY,
        election_id INT NOT NULL,
        name VARCHAR(150) NOT NULL,
        description TEXT,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,

        FOREIGN KEY (election_id)
        REFERENCES elections(id)
    )
    """)

        cur.execute("""
            CREATE TABLE IF NOT EXISTS admin_logs (
                id INT AUTO_INCREMENT PRIMARY KEY,
                admin_id INT NOT NULL,
                action VARCHAR(255) NOT NULL,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,

                FOREIGN KEY (admin_id)
                REFERENCES voters(id)
            )
        """)

        # Add identity verification column if missing.
        cur.execute(
            "SELECT COUNT(*) FROM information_schema.COLUMNS "
            "WHERE TABLE_SCHEMA = DATABASE() "
            "AND TABLE_NAME = 'voters' "
            "AND COLUMN_NAME = 'identity_verified'"
        )

        if cur.fetchone()[0] == 0:
            cur.execute(
                """
                ALTER TABLE voters
                ADD COLUMN identity_verified
                TINYINT(1) NOT NULL DEFAULT 0
                """
            )

        # =========================
        # ELECTIONS TABLE
        # =========================

        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS elections (
                id INT AUTO_INCREMENT PRIMARY KEY,
                name VARCHAR(150) NOT NULL,
                type VARCHAR(100) NOT NULL,
                icon VARCHAR(10) NOT NULL DEFAULT 'A',
                `position` VARCHAR(100) NOT NULL,
                description VARCHAR(255) NOT NULL DEFAULT '',
                starts_at DATE NOT NULL,
                ends_at DATE NOT NULL,
                status ENUM('active','upcoming','closed')
                    NOT NULL DEFAULT 'upcoming'
            ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
            """
        )

        # =========================
        # VOTES TABLE
        # =========================

        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS votes (
                id INT AUTO_INCREMENT PRIMARY KEY,
                user_id INT NOT NULL,
                election_id INT NOT NULL,
                voted_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,

                UNIQUE KEY uq_user_election (user_id, election_id),

                CONSTRAINT fk_votes_voter
                    FOREIGN KEY (user_id)
                    REFERENCES voters(id) ON DELETE CASCADE,

                CONSTRAINT fk_votes_election
                    FOREIGN KEY (election_id)
                    REFERENCES elections(id) ON DELETE CASCADE

            ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
            """
        )

        # =========================
        # ENCRYPTED BALLOT TABLE
        # =========================

        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS ballot_payloads (
                commitment CHAR(64) PRIMARY KEY,
                election_id INT NOT NULL,
                encrypted_ballot LONGTEXT NOT NULL,
                transaction_hash CHAR(66) NOT NULL,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,

                CONSTRAINT fk_ballot_election
                    FOREIGN KEY (election_id)
                    REFERENCES elections(id)
                    ON DELETE CASCADE

            ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
            """
        )

        # =========================
        # SEED ELECTIONS
        # =========================

        cur.execute("SELECT COUNT(*) FROM elections")

        if cur.fetchone()[0] == 0:

            cur.executemany(
                """
                INSERT INTO elections
                (name, type, icon, `position`, description,
                 starts_at, ends_at, status)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                """,
                [
                    (
                        "Student Council Election 2026",
                        "Annual Student Council",
                        "\u25c8",
                        "President",
                        "Annual election for the Student Council. "
                        "Choose your representatives and make your voice heard.",
                        "2026-10-10",
                        "2026-10-15",
                        "active",
                    ),
                    (
                        "Department Representative 2026",
                        "Department Representative",
                        "\u25c7",
                        "Representative",
                        "Elect your Department Representative for the 2026 "
                        "academic term. Your voice shapes department policy.",
                        "2026-10-08",
                        "2026-10-12",
                        "active",
                    ),
                    (
                        "Academic Committee Election",
                        "Academic Committee",
                        "\U0001F393",
                        "Committee Member",
                        "Select members of the Academic Committee who will "
                        "coordinate academic initiatives this year.",
                        "2026-10-20",
                        "2026-10-23",
                        "upcoming",
                    ),
                ],
            )

        conn.commit()

    except Exception:
        conn.rollback()
        raise

    finally:
        cur.close()
        conn.close()


ensure_schema()



# =========================
# HELPERS
# =========================

def now_str():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def format_date(value):
    """Date/str -> '10 Oct 2026'."""
    if value is None or value == "":
        return ""
    if isinstance(value, str):
        value = datetime.strptime(value[:10], "%Y-%m-%d").date()
    return value.strftime("%d %b %Y")


def format_period(starts_at, ends_at):
    """'2026-10-10' + '2026-10-15' -> '10 Oct - 15 Oct 2026'."""
    start = starts_at
    end = ends_at
    if isinstance(start, str):
        start = datetime.strptime(start[:10], "%Y-%m-%d").date()
    if isinstance(end, str):
        end = datetime.strptime(end[:10], "%Y-%m-%d").date()
    if start.year == end.year:
        return f"{start:%d %b} \u2013 {end:%d %b %Y}"
    return f"{start:%d %b %Y} \u2013 {end:%d %b %Y}"


def format_timestamp(value):
    """'2026-10-18 10:35:00' -> '18 Oct 2026 \u00b7 10:35'."""
    if not value:
        return ""
    if isinstance(value, str):
        value = datetime.strptime(value[:19], "%Y-%m-%d %H:%M:%S")
    return value.strftime("%d %b %Y \u00b7 %H:%M")


def friendly_time(value):
    """Same-day timestamps render as 'Today \u00b7 10:42 AM'."""
    if not value:
        return ""
    if isinstance(value, str):
        value = datetime.strptime(value[:19], "%Y-%m-%d %H:%M:%S")
    if value.date() == datetime.now().date():
        return "Today \u00b7 " + value.strftime("%I:%M %p").lstrip("0")
    return format_timestamp(value)


def election_dict(row):
    """Elections row -> template dict with formatted date strings."""
    election = dict(row)
    election["starts_display"] = format_date(election["starts_at"])
    election["ends_display"] = format_date(election["ends_at"])
    election["period_display"] = format_period(
        election["starts_at"], election["ends_at"]
    )
    return election


# =========================
# SESSION / CURRENT VOTER
# =========================

@app.before_request
def load_voter():
    """Resolve the logged-in voter for every request."""
    g.voter = None
    voter_id = session.get("voter_id")
    if voter_id is None:
        return
    conn = get_db()
    cur = conn.cursor(dictionary=True)
    try:
        cur.execute("SELECT * FROM voters WHERE id = %s", (voter_id,))
        row = cur.fetchone()
    finally:
        cur.close()
    if row is None:
        session.clear()
        return
    row["full_name"] = f"{row['first_name']} {row['last_name']}"
    row["initial"] = (row["first_name"] or "?")[:1].upper()
    row["identity_verified"] = bool(row.get("identity_verified"))
    row["voter_id_display"] = "AV-%05d" % row["id"]
    row["created_date"] = (
        format_date(row["created_at"]) if row.get("created_at") else ""
    )
    row["created_display"] = (
        format_timestamp(row["created_at"]) if row.get("created_at") else ""
    )
    g.voter = row


@app.context_processor
def inject_voter():
    """Expose `voter` to every template, including shared partials."""
    return {"voter": g.get("voter")}


def login_required(view):
    """Require login and completed face verification."""

    @wraps(view)
    def wrapped(*args, **kwargs):
        if g.get("voter") is None:
            return redirect(url_for("login", next=request.path))

        allowed_pages = {
            "face_registration",
            "face_login_verification",
            "logout"
        }

        if (
            not session.get("face_verified", False)
            and request.endpoint not in allowed_pages
        ):
            return redirect(url_for("face_login_verification"))

        return view(*args, **kwargs)

    return wrapped


def start_session(voter_id):
    session.clear()
    session["voter_id"] = voter_id
    session["login_at"] = now_str()


# =========================
# AUTH ROUTES
# =========================

@app.route("/")
def home():
    if g.get("voter"):
        return redirect(url_for("dashboard"))
    return redirect(url_for("login"))




@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "GET":
        return render_template("login.html", error=None)

    email = request.form.get("email", "").strip()
    password = request.form.get("password", "")
    remember_me = request.form.get("remember_me") == "yes"

    conn = get_db()
    cur = conn.cursor(dictionary=True)

    try:
        cur.execute(
            "SELECT * FROM voters WHERE email = %s",
            (email,)
        )
        voter = cur.fetchone()
    finally:
        cur.close()
        conn.close()

        if voter is None or not check_password_hash(
        voter["password_hash"], password
    ):
            return render_template(
                "login.html",
                error="Invalid email or password. Please try again."
            )

        if voter["role"] == "admin":
            return render_template(
                "login.html",
                error="Please use the Admin Login button."
            )

    # Start a fresh authenticated session
    session.clear()
    start_session(voter["id"])

    # Remember the session for 30 days if selected
    session.permanent = remember_me

    # Face verification is still required
    session["face_verified"] = False

    return redirect(url_for("face_login_verification"))



@app.route("/face-registration", methods=["GET", "POST"])
@login_required
def face_registration():
    if request.method == "POST":
        images = request.form.getlist("face_images")

        if not images:
            return render_template(
                "face-registration.html",
                error="No face samples received. Please try again.",
            )

        try:
            engine, threshold = get_face_engine()
        except FileNotFoundError as exc:
            return render_template(
                "face-registration.html",
                error=f"Face recognition models are missing: {exc}",
            )

        embeddings = []

        for image_data in images:
            try:
                if not image_data or "," not in image_data:
                    continue

                _, encoded = image_data.split(",", 1)
                image_bytes = base64.b64decode(encoded, validate=True)
                array = np.frombuffer(image_bytes, dtype=np.uint8)
                frame = cv2.imdecode(array, cv2.IMREAD_COLOR)

                if frame is None:
                    continue

                embedding, _ = engine.embed_from_frame(
                    frame, require_single=True
                )

                if embedding is not None:
                    embeddings.append(
                        np.asarray(embedding, dtype=np.float32).reshape(-1)
                    )

            except (ValueError, TypeError):
                continue

        usable = len(embeddings)

        if usable < 5:
            return render_template(
                "face-registration.html",
                error=(
                    f"Only {usable} clear face samples were captured "
                    "(need at least 5). Please try again."
                ),
            )

        # Average and normalize the captured face embeddings.
        mean_embedding = np.mean(np.stack(embeddings), axis=0)
        norm = np.linalg.norm(mean_embedding)

        if not np.isfinite(norm) or norm == 0:
            return render_template(
                "face-registration.html",
                error="Unable to create a valid face profile. Please try again.",
            )

        mean_embedding = mean_embedding / norm
        current_voter_id = int(g.voter["id"])

        # Check the new face against all other registered voter embeddings.
        conn = get_db()
        cur = conn.cursor()

        try:
            cur.execute(
                "SELECT id FROM voters WHERE id <> %s",
                (current_voter_id,),
            )
            other_voter_ids = [row[0] for row in cur.fetchall()]
        finally:
            cur.close()

        for other_id in other_voter_ids:
            existing_embedding = engine.load_embedding(int(other_id))

            if existing_embedding is None:
                continue

            try:
                similarity = engine.cosine_similarity(
                    mean_embedding, existing_embedding
                )
            except (ValueError, TypeError):
                continue

            if similarity >= threshold:
                return render_template(
                    "face-registration.html",
                    error=(
                        "This face is already registered to another "
                        "account. Please log in with your existing account."
                    ),
                )

        # No matching face found. Save the new embedding.
        saved_path = engine.save_embedding(
            current_voter_id, mean_embedding
        )
        print("FACE EMBEDDING SAVED AT:", saved_path)
        print("FILE EXISTS:", os.path.isfile(saved_path))

        conn = get_db()
        cur = conn.cursor()

        try:
            cur.execute(
                "UPDATE voters SET identity_verified = 1 WHERE id = %s",
                (current_voter_id,),
            )
            conn.commit()
        finally:
            cur.close()

        session["face_verified"] = True
        return redirect(url_for("dashboard"))

    return render_template("face-registration.html")



@app.route("/face-login-verification", methods=["GET", "POST"])
@login_required
def face_login_verification():
    error = None

    if request.method == "POST":
        image_data = request.form.get("face_image", "")

        try:
            if not image_data or "," not in image_data:
                raise ValueError("No face image received.")

            _, encoded = image_data.split(",", 1)
            image_bytes = base64.b64decode(encoded, validate=True)
            array = np.frombuffer(image_bytes, dtype=np.uint8)
            frame = cv2.imdecode(array, cv2.IMREAD_COLOR)

            if frame is None:
                raise ValueError("Invalid image.")

            engine, threshold = get_face_engine()

            captured_embedding, _ = engine.embed_from_frame(
                frame, require_single=True
            )
            if captured_embedding is None:
                error = (
                    "Please position exactly one face in the camera."
                )
            else:
                current_voter_id = int(g.voter["id"])
                stored_embedding = engine.load_embedding(current_voter_id)

                if stored_embedding is None:
                    error = (
                        "Your face registration is incomplete. "
                        "Please register your face again."
                    )
                else:
                    similarity = engine.cosine_similarity(
                        captured_embedding, stored_embedding
                    )

                    if similarity >= threshold:
                        session["face_verified"] = True

                        conn = get_db()
                        cur = conn.cursor()

                        try:
                            cur.execute(
                                "UPDATE voters "
                                "SET identity_verified = 1 WHERE id = %s",
                                (current_voter_id,),
                            )
                            conn.commit()
                        finally:
                            cur.close()

                        return redirect(url_for("dashboard"))

                    error = (
                        "Face did not match your account. "
                        "Please try again."
                    )

        except (ValueError, TypeError):
            error = (
                "Unable to process the captured image. Please try again."
            )

    return render_template(
        "face-verification.html",
        error=error
    )




@app.route("/voter/face-verification", methods=["GET", "POST"])
@login_required
def face_voting_verification():
    error = None

    # Get the election ID from the URL or submitted form.
    election_id = (
        request.args.get("id")
        if request.method == "GET"
        else request.form.get("election_id")
    )

    if not election_id or not str(election_id).isdigit():
        return redirect(url_for("elections"))

    election_id = int(election_id)
    current_voter_id = int(g.voter["id"])

    conn = get_db()
    cur = conn.cursor(dictionary=True)

    try:
        cur.execute(
            "SELECT * FROM elections WHERE id = %s",
            (election_id,),
        )
        election = cur.fetchone()

        if not election:
            return redirect(url_for("elections"))

        cur.execute(
            "SELECT id FROM votes WHERE user_id = %s AND election_id = %s",
            (current_voter_id, election_id),
        )
        existing_vote = cur.fetchone()

        if existing_vote:
            return redirect(
                url_for("election_details", id=election_id)
            )
    finally:
        cur.close()

    if request.method == "POST":
        image_data = request.form.get("face_image", "")

        try:
            if not image_data or "," not in image_data:
                raise ValueError("No face image received.")

            _, encoded = image_data.split(",", 1)
            image_bytes = base64.b64decode(encoded, validate=True)
            array = np.frombuffer(image_bytes, dtype=np.uint8)
            frame = cv2.imdecode(array, cv2.IMREAD_COLOR)

            if frame is None:
                raise ValueError("Invalid image.")

            engine, threshold = get_face_engine()

            captured_embedding, _ = engine.embed_from_frame(
                frame, require_single=True
            )

            if captured_embedding is None:
                error = "Please position exactly one face in the camera."
            else:
                stored_embedding = engine.load_embedding(
                    current_voter_id
                )

                if stored_embedding is None:
                    error = (
                        "Your face registration is incomplete. "
                        "Please register your face again."
                    )
                else:
                    similarity = engine.cosine_similarity(
                        captured_embedding, stored_embedding
                    )

                    if similarity >= threshold:
                        session["voting_face_verified"] = election_id

                        return redirect(
                            url_for("voting_page", id=election_id)
                        )

                    error = (
                        "Face did not match your account. "
                        "Please try again."
                    )

        except (ValueError, TypeError):
            error = (
                "Unable to process the captured image. Please try again."
            )

    return render_template(
        "face-verification.html",
        error=error,
        verification_type="voting",
        election_id=election_id,
    )




@app.route("/voter/voting/<int:id>", methods=["GET", "POST"])
@login_required
def voting_page(id):

    global contract

    # Require face verification for this election.
    if session.get("voting_face_verified") != id:
        return redirect(
            url_for("face_voting_verification", id=id)
        )

    conn = get_db()
    cur = conn.cursor(dictionary=True)

    try:
        cur.execute(
            "SELECT * FROM elections WHERE id = %s",
            (id,)
        )
        election = cur.fetchone()

        if not election:
            return "Election not found", 404

        if election["status"] != "active":
            return "This election is not active.", 403

        cur.execute(
            """
            SELECT id FROM votes
            WHERE user_id = %s AND election_id = %s
            """,
            (g.voter["id"], id)
        )

        if cur.fetchone():
            return redirect(url_for("my_votes"))

        # Fetch candidates from the deployed smart contract.

        blockchain_election_count = (
            contract.functions.electionCount().call()
        )

        print("========== BLOCKCHAIN CHECK ==========")
        print("MySQL Election ID:", id)
        print("Blockchain Election Count:", blockchain_election_count)
        print("Contract Address:", contract.address)
        print("======================================")

        if id > blockchain_election_count:
            return (
                f"Election {id} has not yet been registered "
                "on the blockchain.",
                409
            )

        candidates = contract.functions.getCandidates(id).call()

        if not candidates:
            return "No candidates registered.", 400

        if request.method == "POST":

            candidate_id = request.form.get(
                "candidate_id",
                type=int
            )

            valid_ids = [
                int(candidate[0]) for candidate in candidates
            ]

            if candidate_id not in valid_ids:
                return render_template(
                    "voter/voting.html",
                    election=election,
                    candidates=candidates,
                    error="Please select a valid candidate."
                )

            try:
                # End the previous read transaction.
                conn.commit()

                # Start a fresh transaction for vote submission.
                conn.start_transaction()

                cur.execute(
                    """
                    INSERT INTO votes (user_id, election_id)
                    VALUES (%s, %s)
                    """,
                    (g.voter["id"], id)
                )

                # Encrypt ballot and submit its commitment.
                result = submit_vote(
                    election_id=id,
                    candidate_id=candidate_id,
                    voter_id=g.voter["id"]
                )

                # Store encrypted ballot separately.
                cur.execute(
                    """
                    INSERT INTO ballot_payloads
                    (
                        commitment,
                        election_id,
                        encrypted_ballot,
                        transaction_hash
                    )
                    VALUES (%s, %s, %s, %s)
                    """,
                    (
                        result["commitment"],
                        id,
                        result["encrypted_ballot"],
                        result["transaction_hash"]
                    )
                )

                conn.commit()

                # Prevent another submission from this session.
                session.pop("voting_face_verified", None)

                session["last_vote_transaction"] = (
                    result["transaction_hash"]
                )

                return redirect(url_for("vote_success"))

            except Exception as exc:
                conn.rollback()

                app.logger.exception(
                    "Voting submission failed"
                )

                return render_template(
                    "voter/voting.html",
                    election=election,
                    candidates=candidates,
                    error=(
                        "Your vote could not be completed. "
                        "Please contact the administrator if a "
                        "blockchain transaction was already confirmed."
                    )
                )

    finally:
        cur.close()

    return render_template(
        "voter/voting.html",
        election=election,
        candidates=candidates,
        error=None
    )



@app.route("/voter/vote-success")
@login_required
def vote_success():

    transaction_hash = session.get("last_vote_transaction")

    if not transaction_hash:
        return redirect(url_for("my_votes"))

    conn = get_db()
    cur = conn.cursor(dictionary=True)

    try:
        cur.execute(
            """
            SELECT e.*
            FROM ballot_payloads b
            JOIN elections e ON b.election_id = e.id
            WHERE b.transaction_hash = %s
            LIMIT 1
            """,
            (transaction_hash,)
        )

        election = cur.fetchone()

    finally:
        cur.close()

    if not election:
        return redirect(url_for("my_votes"))

    return render_template(
        "voter/vote_success.html",
        election=election,
        transaction_hash=transaction_hash
    )



@app.route("/register", methods=["GET", "POST"])
def register():
    if g.get("voter"):
        return redirect(url_for("dashboard"))

    error = None

    if request.method == "POST":
        first_name = request.form.get("firstName", "").strip()
        last_name = request.form.get("lastName", "").strip()
        student_id = request.form.get("studentId", "").strip()
        email = request.form.get("email", "").strip()
        password = request.form.get("password", "")
        confirm_password = request.form.get("confirmPassword", "")

        if not all([
            first_name, last_name, student_id,
            email, password, confirm_password
        ]):
            error = "Please fill in all fields."

        elif password != confirm_password:
            error = "Passwords do not match. Please try again."

        elif len(password) < 8:
            error = "Password must contain at least 8 characters."

        else:
            conn = get_db()
            cur = conn.cursor()

            try:
                cur.execute(
                    "SELECT id FROM voters "
                    "WHERE email = %s OR student_id = %s LIMIT 1",
                    (email, student_id),
                )

                existing_voter = cur.fetchone()

                if existing_voter:
                    error = (
                        "User already exists. Please log in "
                        "or use a different email and student ID."
                    )
                else:
                    password_hash = generate_password_hash(password)

                    cur.execute(
                        "INSERT INTO voters "
                        "(first_name, last_name, student_id, email, password_hash) "
                        "VALUES (%s, %s, %s, %s, %s)",
                        (
                            first_name,
                            last_name,
                            student_id,
                            email,
                            password_hash,
                        ),
                    )

                    conn.commit()
                    voter_id = cur.lastrowid

            except mysql.connector.IntegrityError:
                conn.rollback()
                error = (
                    "User already exists. Please log in "
                    "or use a different email and student ID."
                )

            finally:
                cur.close()

            if error is None:
                start_session(voter_id)
                return redirect(url_for("face_registration"))

    return render_template("register.html", error=error)

@app.route("/logout")
def logout():
    session.clear()
    return redirect(url_for("login"))


# =========================
# VOTER PAGES (login required)
# =========================

def user_stats():
    """Aggregate the logged-in voter's participation statistics."""
    conn = get_db()
    cur = conn.cursor(dictionary=True)
    try:
        cur.execute(
            "SELECT * FROM elections WHERE status = 'active'"
            " ORDER BY starts_at DESC"
        )
        active = [election_dict(r) for r in cur.fetchall()]
        cur.execute("SELECT COUNT(*) AS n FROM elections")
        total = cur.fetchone()["n"]
        cur.execute(
            "SELECT election_id FROM votes WHERE user_id = %s",
            (g.voter["id"],),
        )
        voted_ids = {r["election_id"] for r in cur.fetchall()}
    finally:
        cur.close()

    participated = len(voted_ids)
    pending = len([e for e in active if e["id"] not in voted_ids])
    return {
        "active": active,
        "voted_ids": voted_ids,
        "participated": participated,
        "pending": pending,
        "total": total,
        "participation_pct": round(participated / total * 100) if total else 0,
    }


@app.route("/dashboard")
@login_required
def dashboard():
    stats = user_stats()
    current_election = next(
        (e for e in stats["active"] if e["id"] not in stats["voted_ids"]),
        None,
    )
    return render_template(
        "voter/dashboard.html",
        stats=stats,
        current_election=current_election,
        login_display=friendly_time(session.get("login_at")),
    )


@app.route("/voter/elections")
@login_required
def election():
    stats = user_stats()
    conn = get_db()
    cur = conn.cursor(dictionary=True)
    try:
        cur.execute(
            "SELECT * FROM elections WHERE status = 'upcoming'"
            " ORDER BY starts_at"
        )
        upcoming = [election_dict(r) for r in cur.fetchall()]
    finally:
        cur.close()
    return render_template(
        "voter/elections.html",
        active_elections=stats["active"],
        upcoming_elections=upcoming,
        voted_ids=stats["voted_ids"],
    )


@app.route("/voter/election-details")
@login_required
def election_details():
    conn = get_db()
    cur = conn.cursor(dictionary=True)
    try:
        row = None
        election_id = request.args.get("id", type=int)
        if election_id is not None:
            cur.execute(
                "SELECT * FROM elections WHERE id = %s", (election_id,)
            )
            row = cur.fetchone()
        if row is None:
            cur.execute(
                "SELECT * FROM elections WHERE status = 'active'"
                " ORDER BY starts_at DESC LIMIT 1"
            )
            row = cur.fetchone()
        if row is None:
            cur.execute("SELECT * FROM elections ORDER BY id LIMIT 1")
            row = cur.fetchone()

        has_voted = False
        if row is not None:
            cur.execute(
                "SELECT id FROM votes"
                " WHERE user_id = %s AND election_id = %s",
                (g.voter["id"], row["id"]),
            )
            has_voted = cur.fetchone() is not None
    finally:
        cur.close()

    if row is None:
        return redirect(url_for("election"))

    return render_template(
        "voter/election_details.html",
        election=election_dict(row),
        has_voted=has_voted,
    )


@app.route("/voter/my-votes")
@login_required
def my_votes():
    stats = user_stats()
    current_election = next(
        (e for e in stats["active"] if e["id"] not in stats["voted_ids"]),
        None,
    )
    conn = get_db()
    cur = conn.cursor(dictionary=True)
    try:
        cur.execute(
            "SELECT v.voted_at, e.id, e.name, e.type, e.icon,"
            "       e.`position`, e.starts_at, e.ends_at, e.status"
            " FROM votes v JOIN elections e ON e.id = v.election_id"
            " WHERE v.user_id = %s ORDER BY v.voted_at DESC",
            (g.voter["id"],),
        )
        history = []
        for row in cur.fetchall():
            item = election_dict(row)
            item["voted_display"] = format_timestamp(row["voted_at"])
            history.append(item)
    finally:
        cur.close()

    return render_template(
        "voter/my-votes.html",
        stats=stats,
        current_election=current_election,
        history=history,
    )


@app.route("/voter/profile")
@login_required
def voter_profile():
    return render_template("voter/profile.html")

from admin import admin

app.register_blueprint(admin)

if __name__ == "__main__":
    app.run(debug=True)
