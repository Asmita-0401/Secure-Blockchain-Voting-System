
import os
from functools import wraps

from blockchain import w3, contract, ADMIN_ACCOUNT

from flask import (
    Blueprint,
    render_template,
    request,
    redirect,
    url_for,
    session,
    flash,
    current_app,
)

from werkzeug.security import (
    check_password_hash,
    generate_password_hash,
)

admin = Blueprint("admin", __name__, url_prefix="/admin")


# =========================
# DATABASE CONNECTION
# =========================

def get_db():
    return current_app.extensions["aethervote_get_db"]()
 
def check_blockchain_admin():
    """Check Ganache and confirm the configured account is contract admin."""

    if not w3.is_connected():
        raise ConnectionError("Ganache is not connected.")

    on_chain_admin = contract.functions.admin().call()

    if (
        w3.to_checksum_address(ADMIN_ACCOUNT)
        != w3.to_checksum_address(on_chain_admin)
    ):
        raise PermissionError(
            "The configured Ganache account is not the smart contract admin."
        )


def send_blockchain_transaction(function):
    """Send a contract transaction and wait for confirmation."""

    check_blockchain_admin()

    tx_hash = function.transact({
        "from": ADMIN_ACCOUNT,
        "gas": 500000,
    })

    receipt = w3.eth.wait_for_transaction_receipt(
        tx_hash,
        timeout=120,
    )

    if receipt.status != 1:
        raise RuntimeError("Blockchain transaction failed.")

    return receipt


def sync_elections_to_blockchain():
    """
    Register existing MySQL elections on the blockchain in ID order.
    Existing blockchain elections are checked, not recreated.
    """

    check_blockchain_admin()

    conn = get_db()
    cur = conn.cursor(dictionary=True)

    try:
        cur.execute(
            "SELECT id, name FROM elections ORDER BY id ASC"
        )
        election_list = cur.fetchall()
    finally:
        cur.close()

    blockchain_count = contract.functions.electionCount().call()

    for election in election_list:
        election_id = int(election["id"])
        election_name = election["name"]

        if election_id <= blockchain_count:
            existing = contract.functions.elections(
                election_id
            ).call()

            if existing[0] != election_name:
                raise ValueError(
                    f"Election ID {election_id} does not match between "
                    "MySQL and blockchain. No automatic changes were made."
                )

            continue

        if election_id != blockchain_count + 1:
            raise ValueError(
                "Election IDs are not sequential. "
                "Please resolve the ID mismatch before synchronization."
            )

        send_blockchain_transaction(
            contract.functions.createElection(election_name)
        )

        blockchain_count = contract.functions.electionCount().call()

    return blockchain_count


def sync_candidates_to_blockchain(election_id):
    """Register missing MySQL candidates for one election."""

    election_id = int(election_id)

    # Make sure the election exists on-chain first.
    sync_elections_to_blockchain()

    conn = get_db()
    cur = conn.cursor(dictionary=True)

    try:
        cur.execute(
            """
            SELECT id, name
            FROM candidates
            WHERE election_id = %s
            ORDER BY id ASC
            """,
            (election_id,),
        )
        candidate_list = cur.fetchall()
    finally:
        cur.close()

    blockchain_candidates = contract.functions.getCandidates(
        election_id
    ).call()

    if len(blockchain_candidates) > len(candidate_list):
        raise ValueError(
            f"Election {election_id} has more blockchain candidates "
            "than MySQL candidates. Please check the records."
        )

    for index, candidate in enumerate(blockchain_candidates):
        if candidate[1] != candidate_list[index]["name"]:
            raise ValueError(
                f"Candidate mismatch in election {election_id}. "
                "No automatic changes were made."
            )

    for candidate in candidate_list[len(blockchain_candidates):]:
        send_blockchain_transaction(
            contract.functions.addCandidate(
                election_id,
                candidate["name"],
            )
        )

    return contract.functions.getCandidates(election_id).call()

@admin.app_context_processor
def inject_admin_name():
    admin_name = "Administrator"
    admin_id = session.get("admin_id")

    if admin_id:
        conn = get_db()
        cur = conn.cursor(dictionary=True)
        try:
            cur.execute(
                "SELECT first_name, last_name FROM voters WHERE id=%s AND role='admin'",
                (admin_id,)
            )
            row = cur.fetchone()

            if row:
                admin_name = row["first_name"] + " " + row["last_name"]
        finally:
            cur.close()

    return {"admin_name": admin_name}

# =========================
# ADMIN AUTHENTICATION
# =========================

def admin_required(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        if not session.get("admin_id"):
            return redirect(url_for("login"))

        return fn(*args, **kwargs)

    return wrapper


def log_action(action):
    conn = get_db()
    cur = conn.cursor()

    try:
        cur.execute(
            """
            INSERT INTO admin_logs (admin_id, action)
            VALUES (%s, %s)
            """,
            (session["admin_id"], action),
        )
        conn.commit()
    finally:
        cur.close()


# =========================
# ADMIN LOGIN
# Uses the MAIN login.html
# =========================

@admin.route("/login", methods=["GET", "POST"])
def login():

    if request.method == "GET":
        return render_template("login.html", error=None)

    email = request.form.get("email", "").strip()
    password = request.form.get("password", "")

    conn = get_db()
    cur = conn.cursor(dictionary=True)

    try:
        cur.execute(
            """
            SELECT id, email, password_hash
            FROM voters
            WHERE email = %s AND role = 'admin'
            LIMIT 1
            """,
            (email,),
        )

        user = cur.fetchone()

    finally:
        cur.close()

    if user and check_password_hash(
        user["password_hash"], password
    ):
        session.clear()

        session["admin_id"] = user["id"]
        session["admin_email"] = user["email"]

        return redirect(url_for("admin.dashboard"))

    return render_template(
        "login.html",
        error="Invalid admin email or password. Please try again.",
    )


# =========================
# ADMIN REGISTRATION
# Automatically logs in after registration
# =========================

@admin.route("/register", methods=["GET", "POST"])
def register():

    setup_key = os.environ.get("ADMIN_SETUP_KEY")

    # Check whether an admin account already exists.
    conn = get_db()
    cur = conn.cursor()

    try:
        cur.execute("""
            SELECT id
            FROM voters
            WHERE role = 'admin'
            LIMIT 1
        """)
        existing_admin = cur.fetchone()

    finally:
        cur.close()

    admin_exists = existing_admin is not None

    # Always display the registration page on GET.
    if request.method == "GET":
        return render_template(
            "admin/register.html",
            admin_exists=admin_exists
        )

    # Prevent registration if an admin already exists.
    if admin_exists:
        return render_template(
            "admin/register.html",
            admin_exists=True
        )

    # Check setup key only when someone submits the form.
    if not setup_key:
        flash("Admin registration is currently disabled.", "error")
        return render_template(
            "admin/register.html",
            admin_exists=False
        )

    first_name = request.form.get("first_name", "").strip()
    last_name = request.form.get("last_name", "").strip()
    student_id = request.form.get("student_id", "").strip()
    email = request.form.get("email", "").strip()
    password = request.form.get("password", "")
    confirm_password = request.form.get("confirm_password", "")
    submitted_key = request.form.get("setup_key", "")

    # Validate required fields.
    if not all([
        first_name,
        last_name,
        student_id,
        email,
        password,
        confirm_password,
        submitted_key,
    ]):
        flash("Please complete all fields.", "error")
        return render_template(
            "admin/register.html",
            admin_exists=False
        )

    # Validate setup key.
    if submitted_key != setup_key:
        flash("Invalid admin setup key.", "error")
        return render_template(
            "admin/register.html",
            admin_exists=False
        )

    # Validate password.
    if password != confirm_password:
        flash("Passwords do not match.", "error")
        return render_template(
            "admin/register.html",
            admin_exists=False
        )

    if len(password) < 8:
        flash("Password must be at least 8 characters.", "error")
        return render_template(
            "admin/register.html",
            admin_exists=False
        )

    conn = get_db()
    cur = conn.cursor()

    try:
        # Check again before creating the admin.
        cur.execute("""
            SELECT id
            FROM voters
            WHERE role = 'admin'
            LIMIT 1
        """)

        if cur.fetchone():
            conn.rollback()
            return render_template(
                "admin/register.html",
                admin_exists=True
            )

        # Check whether email or student ID already exists.
        cur.execute(
            """
            SELECT id
            FROM voters
            WHERE email = %s OR student_id = %s
            LIMIT 1
            """,
            (email, student_id),
        )

        existing_user = cur.fetchone()

        if existing_user:
            flash(
                "Email or student ID is already registered.",
                "error",
            )
            return render_template(
                "admin/register.html",
                admin_exists=False
            )

        password_hash = generate_password_hash(password)

        # Create admin account.
        cur.execute(
            """
            INSERT INTO voters (
                first_name,
                last_name,
                student_id,
                email,
                password_hash,
                role
            )
            VALUES (%s, %s, %s, %s, %s, 'admin')
            """,
            (
                first_name,
                last_name,
                student_id,
                email,
                password_hash,
            ),
        )

        conn.commit()
        new_admin_id = cur.lastrowid

    except Exception:
        conn.rollback()
        current_app.logger.exception("Admin registration failed")
        flash(
            "Admin account could not be created. Please try again.",
            "error",
        )
        return render_template(
            "admin/register.html",
            admin_exists=False
        )

    finally:
        cur.close()

    # Automatically log in the new admin.
    session.clear()
    session["admin_id"] = new_admin_id
    session["admin_email"] = email

    return redirect(url_for("admin.dashboard"))

    return render_template("admin/register.html")


# =========================
# ADMIN LOGOUT
# =========================

@admin.route("/logout")
def logout():

    session.clear()

    return redirect(url_for("login"))


# =========================
# ADMIN DASHBOARD
# =========================

@admin.route("/")
@admin.route("/dashboard")
@admin_required
def dashboard():

    conn = get_db()
    cur = conn.cursor(dictionary=True)

    try:
        cur.execute(
            "SELECT COUNT(*) AS total FROM voters WHERE role='voter'"
        )
        voters = cur.fetchone()["total"]

        cur.execute(
            "SELECT COUNT(*) AS total FROM elections"
        )
        elections = cur.fetchone()["total"]

        cur.execute(
            """
            SELECT COUNT(*) AS total
            FROM elections
            WHERE status='active'
            """
        )
        active = cur.fetchone()["total"]

        cur.execute(
            "SELECT COUNT(*) AS total FROM votes"
        )
        votes = cur.fetchone()["total"]

    finally:
        cur.close()

    return render_template(
        "admin/dashboard.html",
        voters=voters,
        elections=elections,
        active=active,
        votes=votes,
    )


# =========================
# MANAGE VOTERS
# =========================

@admin.route("/voters")
@admin_required
def voters():

    search = request.args.get("search", "").strip()

    conn = get_db()
    cur = conn.cursor(dictionary=True)

    try:
        cur.execute(
            """
            SELECT id, first_name, last_name, student_id,
                   email, identity_verified, created_at
            FROM voters
            WHERE role = 'voter'
              AND (
                  first_name LIKE %s
                  OR last_name LIKE %s
                  OR email LIKE %s
                  OR student_id LIKE %s
              )
            ORDER BY created_at DESC
            """,
            (f"%{search}%",) * 4,
        )

        voter_list = cur.fetchall()

    finally:
        cur.close()

    return render_template(
        "admin/voters.html",
        voters=voter_list,
        search=search,
    )


# =========================
# MANAGE ELECTIONS
# =========================

@admin.route("/elections")
@admin_required
def elections():

    conn = get_db()
    cur = conn.cursor(dictionary=True)

    try:
        cur.execute(
            "SELECT * FROM elections ORDER BY id DESC"
        )
        election_list = cur.fetchall()

    finally:
        cur.close()

    return render_template(
        "admin/elections.html",
        elections=election_list,
    )


@admin.route("/blockchain/sync", methods=["POST"])
@admin_required
def sync_blockchain():

    try:
        sync_elections_to_blockchain()

        conn = get_db()
        cur = conn.cursor(dictionary=True)

        try:
            cur.execute(
                "SELECT id FROM elections ORDER BY id ASC"
            )
            election_list = cur.fetchall()
        finally:
            cur.close()

        for election in election_list:
            sync_candidates_to_blockchain(election["id"])

        flash(
            "Elections and candidates synchronized with the blockchain.",
            "success",
        )

    except Exception as exc:
        current_app.logger.exception(
            "Blockchain synchronization failed"
        )
        flash(
            f"Blockchain synchronization failed: {exc}",
            "error",
        )

    return redirect(url_for("admin.elections"))

@admin.route("/elections/create", methods=["GET", "POST"])
@admin_required
def create_election():

    if request.method == "POST":

        name = request.form.get("name", "").strip()
        election_type = request.form.get("type", "").strip()
        position = request.form.get("position", "").strip()
        description = request.form.get("description", "").strip()
        starts_at = request.form.get("starts_at")
        ends_at = request.form.get("ends_at")

        if not all([
            name,
            election_type,
            position,
            starts_at,
            ends_at,
        ]):
            flash("Please complete all required fields.", "error")
            return redirect(url_for("admin.create_election"))

        if starts_at > ends_at:
            flash(
                "The end date must be after the start date.",
                "error",
            )
            return redirect(url_for("admin.create_election"))

        conn = get_db()
        cur = conn.cursor()

        try:
            # First synchronize any older MySQL elections.
            sync_elections_to_blockchain()

            blockchain_count = contract.functions.electionCount().call()

            cur.execute("SELECT COALESCE(MAX(id), 0) + 1 FROM elections")
            next_mysql_id = int(cur.fetchone()[0])

            if next_mysql_id != blockchain_count + 1:
                raise ValueError(
                    "The next MySQL election ID does not match "
                    "the next blockchain election ID."
                )

            # Register on blockchain first.
            send_blockchain_transaction(
                contract.functions.createElection(name)
            )

            # Then save in MySQL.
            cur.execute(
                """
                INSERT INTO elections
                    (name, type, position, description,
                     starts_at, ends_at, status)
                VALUES (%s, %s, %s, %s, %s, %s, 'upcoming')
                """,
                (
                    name,
                    election_type,
                    position,
                    description,
                    starts_at,
                    ends_at,
                ),
            )

            conn.commit()

        except Exception as exc:
            conn.rollback()
            current_app.logger.exception(
                "Election creation failed"
            )
            flash(
                f"Election could not be created: {exc}",
                "error",
            )
            return redirect(url_for("admin.create_election"))

        finally:
            cur.close()

        log_action(f"Created election: {name}")

        flash(
            "Election created in MySQL and registered on blockchain.",
            "success",
        )

        return redirect(url_for("admin.elections"))

    return render_template("admin/election_form.html")

@admin.route(
    "/elections/<int:election_id>/status",
    methods=["POST"],
)
@admin_required
def update_election_status(election_id):

    status = request.form.get("status")

    if status not in ("active", "upcoming", "closed"):
        flash("Invalid election status.", "error")
        return redirect(url_for("admin.elections"))

    conn = get_db()
    cur = conn.cursor()

    try:
        cur.execute(
            """
            UPDATE elections
            SET status = %s
            WHERE id = %s
            """,
            (status, election_id),
        )

        conn.commit()

    finally:
        cur.close()

    log_action(
        f"Changed election {election_id} status to {status}"
    )

    return redirect(url_for("admin.elections"))


# =========================
# MANAGE CANDIDATES
# =========================

@admin.route("/candidates")
@admin_required
def candidates():

    conn = get_db()
    cur = conn.cursor(dictionary=True)

    try:
        cur.execute(
            """
            SELECT c.*, e.name AS election_name
            FROM candidates c
            JOIN elections e ON e.id = c.election_id
            ORDER BY c.id DESC
            """
        )

        candidate_list = cur.fetchall()

    finally:
        cur.close()

    return render_template(
        "admin/candidates.html",
        candidates=candidate_list,
    )


@admin.route("/candidates/create", methods=["GET", "POST"])
@admin_required
def create_candidate():

    conn = get_db()
    cur = conn.cursor(dictionary=True)

    try:
        cur.execute(
            "SELECT id, name FROM elections ORDER BY id ASC"
        )
        election_list = cur.fetchall()

        if request.method == "GET":
            return render_template(
                "admin/candidate_form.html",
                elections=election_list,
            )

        name = request.form.get("name", "").strip()
        election_id = request.form.get("election_id", type=int)
        description = request.form.get("description", "").strip()

        if not name or not election_id:
            flash(
                "Candidate name and election are required.",
                "error",
            )
            return redirect(url_for("admin.create_candidate"))

        cur.execute(
            "SELECT id FROM elections WHERE id = %s",
            (election_id,),
        )

        if not cur.fetchone():
            flash("Selected election does not exist.", "error")
            return redirect(url_for("admin.create_candidate"))

        # Ensure this election and its existing candidates are on-chain.
        sync_candidates_to_blockchain(election_id)

        # Insert the candidate in MySQL, then register on-chain.
        cur.execute(
            """
            INSERT INTO candidates
                (name, election_id, description)
            VALUES (%s, %s, %s)
            """,
            (name, election_id, description),
        )

        send_blockchain_transaction(
            contract.functions.addCandidate(
                election_id,
                name,
            )
        )

        conn.commit()

    except Exception as exc:
        conn.rollback()
        current_app.logger.exception(
            "Candidate creation failed"
        )
        flash(
            f"Candidate could not be created: {exc}",
            "error",
        )
        return redirect(url_for("admin.create_candidate"))

    finally:
        cur.close()

    log_action(f"Added candidate: {name}")

    flash(
        "Candidate added in MySQL and registered on blockchain.",
        "success",
    )

    return redirect(url_for("admin.candidates"))

# =========================
# ELECTION RESULTS
# =========================

@admin.route("/results")
@admin_required
def results():

    conn = get_db()
    cur = conn.cursor(dictionary=True)

    try:
        cur.execute(
            """
            SELECT e.id, e.name, e.status,
                   COUNT(v.id) AS total_votes
            FROM elections e
            LEFT JOIN votes v ON v.election_id = e.id
            GROUP BY e.id, e.name, e.status
            ORDER BY e.id DESC
            """
        )

        result_list = cur.fetchall()

    finally:
        cur.close()

    return render_template(
        "admin/results.html",
        results=result_list,
    )


# =========================
# BLOCKCHAIN TRANSACTIONS
# =========================

@admin.route("/blockchain")
@admin_required
def blockchain():

    conn = get_db()
    cur = conn.cursor(dictionary=True)

    try:
        cur.execute(
            """
            SELECT election_id, transaction_hash, created_at
            FROM ballot_payloads
            ORDER BY created_at DESC
            """
        )

        transactions = cur.fetchall()

    finally:
        cur.close()

    return render_template(
        "admin/blockchain.html",
        transactions=transactions,
    )


@admin.route("/profile", methods=["GET", "POST"])
@admin_required
def profile():

    conn = get_db()
    cur = conn.cursor(dictionary=True)

    try:
        admin_id = session.get("admin_id")

        if request.method == "POST":
            first_name = request.form.get("first_name", "").strip()
            last_name = request.form.get("last_name", "").strip()
            email = request.form.get("email", "").strip().lower()

            if not first_name or not last_name or not email:
                flash("All profile fields are required.", "error")

            else:
                cur.execute(
                    "SELECT id FROM voters WHERE email=%s AND id!=%s",
                    (email, admin_id)
                )

                if cur.fetchone():
                    flash("This email address is already in use.", "error")
                else:
                    cur.execute("""
                        UPDATE voters
                        SET first_name=%s, last_name=%s, email=%s
                        WHERE id=%s AND role='admin'
                    """, (first_name, last_name, email, admin_id))

                    conn.commit()
                    session["admin_email"] = email

                    flash("Profile updated successfully.", "success")

            return redirect(url_for("admin.profile"))

        cur.execute("""
            SELECT id, first_name, last_name, email, student_id
            FROM voters
            WHERE id=%s AND role='admin'
        """, (admin_id,))

        admin_user = cur.fetchone()

        if not admin_user:
            session.clear()
            flash("Admin account not found.", "error")
            return redirect(url_for("login"))

        return render_template("admin/profile.html", admin=admin_user)

    finally:
        cur.close()


@admin.route("/change-password", methods=["POST"])
@admin_required
def change_password():

    conn = get_db()
    cur = conn.cursor(dictionary=True)

    try:
        admin_id = session.get("admin_id")

        current_password = request.form.get("current_password", "")
        new_password = request.form.get("new_password", "")
        confirm_password = request.form.get("confirm_password", "")

        cur.execute("""
            SELECT password_hash
            FROM voters
            WHERE id=%s AND role='admin'
        """, (admin_id,))

        admin_user = cur.fetchone()

        if not admin_user:
            flash("Admin account not found.", "error")

        elif not check_password_hash(
            admin_user["password_hash"], current_password
        ):
            flash("Your current password is incorrect.", "error")

        elif len(new_password) < 8:
            flash("New password must contain at least 8 characters.", "error")

        elif new_password != confirm_password:
            flash("New passwords do not match.", "error")

        else:
            new_hash = generate_password_hash(new_password)

            cur.execute("""
                UPDATE voters
                SET password_hash=%s
                WHERE id=%s AND role='admin'
            """, (new_hash, admin_id))

            conn.commit()

            flash("Password updated successfully.", "success")

        return redirect(url_for("admin.profile"))

    finally:
        cur.close()



# =========================
# ADMIN ACTIVITY LOGS
# =========================

@admin.route("/logs")
@admin_required
def logs():

    conn = get_db()
    cur = conn.cursor(dictionary=True)

    try:
        cur.execute(
            """
            SELECT l.action, l.created_at, v.email
            FROM admin_logs l
            JOIN voters v ON v.id = l.admin_id
            ORDER BY l.created_at DESC
            """
        )

        log_list = cur.fetchall()

    finally:
        cur.close()

    return render_template(
        "admin/logs.html",
        logs=log_list,
    )
