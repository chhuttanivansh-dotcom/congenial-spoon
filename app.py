"""GHS Room Exchange System  (Flask + MySQL)

Flow:  student posts room + wish  ->  finds mutual matches  ->  sends request
       ->  peer accepts  ->  admin approves  ->  rooms are really swapped.
"""
from __future__ import annotations

import os
import re
import secrets
import time
import socket
from collections import defaultdict
from datetime import timedelta
from functools import wraps

import click
import pymysql
from dotenv import load_dotenv
from flask import (Flask, abort, current_app, flash, g, redirect, render_template,
                   request, session, url_for)
from pymysql.cursors import DictCursor
from werkzeug.security import check_password_hash, generate_password_hash

load_dotenv()
APP_DIR = os.path.dirname(os.path.abspath(__file__))

# ---- Edit these lists to match your real hostel ------------------------------
HOSTELS = ["GHS"]
BLOCKS = [f"B{i}" for i in range(1, 9)]          # B1 ... B8
ROOM_TYPES = ["Single", "Double", "Triple"]
GENDERS = ["Male", "Female", "Other"]
ENFORCE_SAME_GENDER = True                       # only match students of the same gender
# ------------------------------------------------------------------------------

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
ROOM_RE = re.compile(r"^[A-Za-z0-9\-]{1,10}$")
PHONE_RE = re.compile(r"^\+[1-9][0-9]{6,14}$")
OPEN_STATES = ("pending_peer", "pending_admin")
PASSWORD_ATTEMPTS = defaultdict(lambda: {"count": 0, "until": 0})

STATUS_LABELS = {
    "pending_peer": "Waiting for peer",
    "pending_admin": "Waiting for admin",
    "approved": "Approved - rooms swapped",
    "rejected_by_peer": "Declined by peer",
    "rejected_by_admin": "Rejected by admin",
    "cancelled": "Cancelled",
}


# ============================ database helpers ================================
def get_db() -> pymysql.connections.Connection:
    if "db" not in g:
        c = current_app.config
        g.db = pymysql.connect(
            host=c["DB_HOST"], port=c["DB_PORT"], user=c["DB_USER"],
            password=c["DB_PASSWORD"], database=c["DB_NAME"],
            charset="utf8mb4", cursorclass=DictCursor, autocommit=False,
        )
    return g.db


def q_all(sql, args=None):
    with get_db().cursor() as cur:
        cur.execute(sql, args)
        return cur.fetchall()


def q_one(sql, args=None):
    with get_db().cursor() as cur:
        cur.execute(sql, args)
        return cur.fetchone()


def run(sql, args=None) -> int:
    with get_db().cursor() as cur:
        return cur.execute(sql, args)


def commit():
    get_db().commit()


def rollback():
    get_db().rollback()


# =============================== small helpers ================================
def room_key(l) -> str:
    return f"{l['hostel']}|{l['block']}|{l['room_number']}|{l['room_type']}"


def safe_next(target: str | None) -> str | None:
    if target and target.startswith("/") and not target.startswith("//"):
        return target
    return None


def normalize_phone(value: str) -> str:
    phone = re.sub(r"[^0-9+]", "", value.strip())
    if phone.startswith("+"):
        return phone
    digits = re.sub(r"[^0-9]", "", phone)
    if len(digits) == 10:
        return f"+91{digits}"
    if len(digits) == 12 and digits.startswith("91"):
        return f"+{digits}"
    if len(digits) >= 7:
        return f"+91{digits}"
    return digits


def demo_otp_enabled():
    return (os.environ.get("APP_ENV", "development").lower() != "production"
            and os.environ.get("OTP_MODE", "demo").lower() == "demo")


def create_demo_otp(phone: str, prefix: str):
    otp = f"{secrets.randbelow(1000000):06d}"
    session[f"{prefix}_pending"] = True
    session[f"{prefix}_phone"] = phone
    session[f"{prefix}_hash"] = generate_password_hash(otp)
    session[f"{prefix}_expires"] = int(time.time()) + 300
    session[f"{prefix}_last_sent"] = int(time.time())
    session[f"{prefix}_attempts"] = 0
    print(f"[DEMO OTP] Phone: {phone} OTP: {otp} (expires in 5 minutes)")
    return otp


def verify_demo_otp(otp: str, prefix: str) -> tuple[bool, str | None]:
    otp = re.sub(r"[^0-9]", "", otp)
    if not session.get(f"{prefix}_pending"):
        return False, "Request a new OTP first."
    if int(time.time()) > int(session.get(f"{prefix}_expires", 0)):
        session.pop(f"{prefix}_pending", None)
        return False, "The OTP expired. Request a new OTP."
    if len(otp) != 6:
        return False, "Enter the complete 6-digit OTP."
    attempts = int(session.get(f"{prefix}_attempts", 0)) + 1
    session[f"{prefix}_attempts"] = attempts
    if attempts > 5:
        session.pop(f"{prefix}_pending", None)
        return False, "Too many incorrect OTP attempts. Request a new OTP."
    otp_hash = session.get(f"{prefix}_hash")
    if not otp_hash or not check_password_hash(otp_hash, otp):
        return False, "The OTP is incorrect."
    return True, None


def register_local_hostname(port: int = 80):
    """Advertise ghs-room-exchange.local on the local Wi-Fi network."""
    if os.environ.get("APP_ENV", "development").lower() == "production":
        return None
    try:
        from zeroconf import IPVersion, ServiceInfo, Zeroconf

        probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        probe.connect(("8.8.8.8", 80))
        ip_address = probe.getsockname()[0]
        probe.close()

        zeroconf = Zeroconf(ip_version=IPVersion.V4Only)
        info = ServiceInfo(
            "_http._tcp.local.",
            "GHS Hostel Room Exchange._http._tcp.local.",
            port=port,
            properties={"path": "/", "name": "GHS Hostel Room Exchange"},
            server="ghs-room-exchange.local.",
            addresses=[socket.inet_aton(ip_address)],
        )
        zeroconf.register_service(info)
        return zeroconf
    except Exception as exc:
        print(f"[LOCAL HOSTNAME] Could not advertise mDNS name: {exc}")
        return None


def audit_event(event_type: str, user_id: int | None = None, details: str | None = None):
    try:
        run("INSERT INTO audit_events (event_type,user_id,details,ip_address) VALUES (%s,%s,%s,%s)",
            (event_type, user_id, details, request.remote_addr if request else None))
    except Exception:
        rollback()


def login_required(role: str | None = None):
    def deco(f):
        @wraps(f)
        def wrapper(*a, **k):
            if not g.user:
                flash("Please log in first.", "error")
                return redirect(url_for("login", next=request.path))
            if role and g.user["role"] != role:
                abort(403)
            return f(*a, **k)
        return wrapper
    return deco


def find_matches(listing, gender):
    """Listings that want MY room and whose room is what I want (mutual match)."""
    sql = """
        SELECT l.*, u.name, u.gender
          FROM listings l JOIN users u ON u.id = l.user_id
         WHERE l.status = 'active' AND l.user_id <> %(uid)s
           AND (%(wh)s IS NULL OR l.hostel      = %(wh)s)
           AND (%(wb)s IS NULL OR l.block       = %(wb)s)
           AND (%(wr)s IS NULL OR l.room_number = %(wr)s)
           AND (%(wt)s IS NULL OR l.room_type   = %(wt)s)
           AND (l.want_hostel      IS NULL OR l.want_hostel      = %(mh)s)
           AND (l.want_block       IS NULL OR l.want_block       = %(mb)s)
           AND (l.want_room_number IS NULL OR l.want_room_number = %(mr)s)
           AND (l.want_room_type   IS NULL OR l.want_room_type   = %(mt)s)
    """
    if ENFORCE_SAME_GENDER:
        sql += " AND u.gender = %(g)s"
    sql += " ORDER BY l.updated_at"
    return q_all(sql, {
        "uid": listing["user_id"],
        "wh": listing["want_hostel"], "wb": listing["want_block"],
        "wr": listing["want_room_number"], "wt": listing["want_room_type"],
        "mh": listing["hostel"], "mb": listing["block"],
        "mr": listing["room_number"], "mt": listing["room_type"],
        "g": gender,
    })


def parse_listing_form(form):
    """Validate the 'my room' form. Returns (values, errors)."""
    v = {k: form.get(k, "").strip() for k in (
        "hostel", "block", "room_number", "room_type",
        "want_hostel", "want_block", "want_room_number", "want_room_type")}
    errors = []
    if v["hostel"] not in HOSTELS:
        errors.append("Choose your current hostel.")
    if v["block"] not in BLOCKS:
        errors.append("Choose your current block.")
    if v["room_type"] not in ROOM_TYPES:
        errors.append("Choose your current room type.")
    v["room_number"] = v["room_number"].upper()
    if not ROOM_RE.match(v["room_number"]):
        errors.append("Room number can only have letters, digits and '-' (max 10 characters).")

    v["want_room_number"] = v["want_room_number"].upper()
    for key, allowed, label in (("want_hostel", HOSTELS, "hostel"),
                                ("want_block", BLOCKS, "block"),
                                ("want_room_type", ROOM_TYPES, "room type")):
        if v[key] and v[key] not in allowed:
            errors.append(f"Invalid wanted {label}.")
    if v["want_room_number"] and not ROOM_RE.match(v["want_room_number"]):
        errors.append("Wanted room number is not valid.")
    for k in ("want_hostel", "want_block", "want_room_number", "want_room_type"):
        v[k] = v[k] or None

    wants = {k: v[k] for k in ("want_hostel", "want_block", "want_room_number", "want_room_type")}
    if not any(wants.values()):
        errors.append("Tell us what you want: pick at least one of hostel, block, room number or room type.")
    else:
        same = all(v[w] is None or v[w] == v[c] for w, c in (
            ("want_hostel", "hostel"), ("want_block", "block"),
            ("want_room_number", "room_number"), ("want_room_type", "room_type")))
        if same:
            errors.append("What you want is the same as the room you already have.")
    return v, errors


def cancel_open_peer_requests(user_id: int):
    run("UPDATE exchange_requests SET status='cancelled' "
        "WHERE status='pending_peer' AND (requester_id=%s OR target_id=%s)", (user_id, user_id))


# ================================= app factory ================================
def create_app() -> Flask:
    app = Flask(__name__)
    app.config.update(
        SECRET_KEY=os.environ.get("SECRET_KEY", "dev-only-change-me"),
        DB_HOST=os.environ.get("DB_HOST", "127.0.0.1"),
        DB_PORT=int(os.environ.get("DB_PORT", 3306)),
        DB_USER=os.environ.get("DB_USER", "root"),
        DB_PASSWORD=os.environ.get("DB_PASSWORD", ""),
        DB_NAME=os.environ.get("DB_NAME", "ghs_room_exchange"),
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        SESSION_COOKIE_SECURE=os.environ.get("SESSION_COOKIE_SECURE", "0") == "1",
        PERMANENT_SESSION_LIFETIME=timedelta(hours=8),
        APP_ENV=os.environ.get("APP_ENV", "development"),
        OTP_MODE=os.environ.get("OTP_MODE", "demo"),
    )

    @app.teardown_appcontext
    def close_db(_exc):
        db = g.pop("db", None)
        if db is not None:
            db.close()          # anything not committed is rolled back

    @app.before_request
    def load_user_and_check_csrf():
        g.user = None
        if session.get("uid"):
            g.user = q_one("SELECT id, name, email, phone, gender, role, email_verified, phone_verified FROM users WHERE id=%s",
                           (session["uid"],))
            if g.user is None:
                session.clear()
        if request.method == "POST":
            sent = request.form.get("_csrf", "")
            real = session.get("_csrf", "")
            if not real or not secrets.compare_digest(real, sent):
                abort(400, "Your form expired. Go back, refresh the page and try again.")

    @app.after_request
    def add_security_headers(response):
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
        if request.is_secure:
            response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
        return response

    @app.context_processor
    def inject_globals():
        if "_csrf" not in session:
            session["_csrf"] = secrets.token_hex(16)
        return {"csrf_token": session["_csrf"], "current_user": g.get("user"),
                "status_labels": STATUS_LABELS}

    @app.template_filter("room")
    def room_filter(x):
        h, b, n, t = x.split("|") if isinstance(x, str) else (
            x["hostel"], x["block"], x["room_number"], x["room_type"])
        return f"{h}, Block {b}, Room {n} ({t})"

    @app.template_filter("wants")
    def wants_filter(l):
        parts = []
        if l["want_hostel"]:
            parts.append(l["want_hostel"])
        if l["want_block"]:
            parts.append(f"Block {l['want_block']}")
        if l["want_room_number"]:
            parts.append(f"Room {l['want_room_number']}")
        if l["want_room_type"]:
            parts.append(l["want_room_type"])
        return ", ".join(parts) or "Any"

    @app.errorhandler(pymysql.err.OperationalError)
    def db_down(_e):
        return render_template(
            "error.html", code=503, title="Cannot reach the database",
            message="Check that MySQL is running and that the DB_* values in your .env file are correct."), 503

    for code, title in ((400, "Request not accepted"), (403, "Not allowed"), (404, "Page not found")):
        app.register_error_handler(code, lambda e, c=code, t=title: (
            render_template("error.html", code=c, title=t,
                            message=getattr(e, "description", "")), c))

    register_routes(app)
    register_cli(app)
    app.extensions["local_mdns"] = register_local_hostname(port=80)
    return app


# ================================== routes ====================================
def register_routes(app: Flask) -> None:

    # ---------- public pages ----------
    @app.route("/")
    def index():
        stats = q_one("""SELECT
            (SELECT COUNT(*) FROM listings WHERE status='active')        AS active_count,
            (SELECT COUNT(*) FROM exchange_requests WHERE status='approved') AS swapped_count,
            (SELECT COUNT(*) FROM exchange_requests WHERE status='pending_admin') AS waiting_count""")
        return render_template("index.html", stats=stats)

    @app.route("/register", methods=["GET", "POST"])
    def register():
        if request.method == "POST":
            f = {k: request.form.get(k, "").strip() for k in ("name", "email", "phone", "gender")}
            f["email"] = f["email"].lower()
            f["phone"] = normalize_phone(f["phone"])
            pw, pw2 = request.form.get("password", ""), request.form.get("confirm", "")
            errors = []
            if not f["name"] or len(f["name"]) > 100:
                errors.append("Enter your name (up to 100 characters).")
            if not EMAIL_RE.match(f["email"]) or len(f["email"]) > 150:
                errors.append("Enter a valid email address.")
            if not PHONE_RE.match(f["phone"]):
                errors.append("Enter a valid 10-digit Indian phone number or an international number starting with +.")
            if f["gender"] not in GENDERS:
                errors.append("Choose your gender.")
            if len(pw) < 8:
                errors.append("Password must be at least 8 characters.")
            if pw != pw2:
                errors.append("The two passwords do not match.")
            if not errors:
                try:
                    run("INSERT INTO users (name,email,phone,password_hash,gender) VALUES (%s,%s,%s,%s,%s)",
                        (f["name"], f["email"], f["phone"], generate_password_hash(pw), f["gender"]))
                    user_id = get_db().insert_id()
                    audit_event("account_created", user_id, "Account registered")
                    commit()
                    flash("Account created. Log in to continue.", "success")
                    return redirect(url_for("login"))
                except pymysql.err.IntegrityError:
                    rollback()
                    errors.append("This email or phone number is already registered. Try logging in.")
            for e in errors:
                flash(e, "error")
            return render_template("register.html", form=f, genders=GENDERS)
        return render_template("register.html", form={}, genders=GENDERS)

    @app.route("/login", methods=["GET", "POST"])
    def login():
        otp_pending = bool(session.get("otp_pending"))
        if request.method == "POST":
            action = request.form.get("action", "password")

            if action == "request_otp":
                phone = normalize_phone(request.form.get("phone", ""))
                user = q_one("SELECT * FROM users WHERE phone=%s", (phone,)) if PHONE_RE.match(phone) else None
                if not user:
                    flash("No account uses this phone number.", "error")
                    return render_template("login.html", otp_pending=False)
                now = int(time.time())
                if now - int(session.get("otp_last_sent", 0)) < 60:
                    flash("Please wait before requesting another OTP.", "error")
                    return render_template("login.html", otp_pending=True, phone=phone)
                if not demo_otp_enabled():
                    flash("Phone OTP demo mode is disabled. Configure the production authentication service.", "error")
                    return render_template("login.html", otp_pending=False)
                create_demo_otp(phone, "otp")
                flash("Development demo OTP generated. Check the VS Code terminal.", "success")
                return render_template("login.html", otp_pending=True, phone=phone)

            if action == "verify_otp":
                otp = re.sub(r"[^0-9]", "", request.form.get("otp", ""))
                phone = session.get("otp_phone")
                if not session.get("otp_pending") or not phone:
                    flash("Request a new OTP first.", "error")
                    return render_template("login.html", otp_pending=False)
                if not demo_otp_enabled():
                    flash("Phone OTP demo mode is disabled.", "error")
                    return render_template("login.html", otp_pending=False)
                valid, error = verify_demo_otp(otp, "otp")
                if not valid:
                    flash(error, "error")
                    if "expired" in (error or "") or "too many" in (error or "").lower():
                        return render_template("login.html", otp_pending=False)
                    return render_template("login.html", otp_pending=True, phone=phone)
                user = q_one("SELECT * FROM users WHERE phone=%s", (phone,))
                if not user:
                    flash("The account for this phone number is unavailable.", "error")
                    return render_template("login.html", otp_pending=False)
                session.clear()
                session["uid"] = user["id"]
                session.permanent = True
                audit_event("login", user["id"], "Successful phone OTP login")
                commit()
                flash(f"Welcome, {user['name']}.", "success")
                if user["role"] == "admin":
                    return redirect(url_for("admin_panel"))
                return redirect(safe_next(request.args.get("next")) or url_for("dashboard"))

            identifier = request.form.get("identifier", "").strip()
            password = request.form.get("password", "")
            phone = normalize_phone(identifier)
            if "@" in identifier:
                user = q_one("SELECT * FROM users WHERE email=%s", (identifier.lower(),))
            elif PHONE_RE.match(phone):
                user = q_one("SELECT * FROM users WHERE phone=%s", (phone,))
            else:
                user = None
            ip_key = request.remote_addr or "unknown"
            attempt = PASSWORD_ATTEMPTS[ip_key]
            now = int(time.time())
            if attempt["until"] > now:
                flash("Too many failed login attempts. Try again later.", "error")
                return render_template("login.html", otp_pending=otp_pending,
                                       phone=session.get("otp_phone"))
            if user and check_password_hash(user["password_hash"], password):
                PASSWORD_ATTEMPTS[ip_key] = {"count": 0, "until": 0}
                session.clear()
                session["uid"] = user["id"]
                session.permanent = True
                audit_event("login", user["id"], "Successful password login")
                commit()
                flash(f"Welcome, {user['name']}.", "success")
                if user["role"] == "admin":
                    return redirect(url_for("admin_panel"))
                return redirect(safe_next(request.args.get("next")) or url_for("dashboard"))
            attempt["count"] += 1
            if attempt["count"] >= 5:
                attempt["until"] = now + 900
                attempt["count"] = 0
            flash("Email, phone number or password is wrong.", "error")
        return render_template("login.html", otp_pending=otp_pending,
                               phone=session.get("otp_phone"))

    @app.post("/logout")
    def logout():
        uid = session.get("uid")
        session.clear()
        if uid:
            audit_event("logout", uid, "User logged out")
            commit()
        flash("You are logged out.", "success")
        return redirect(url_for("index"))

    @app.route("/forgot-password", methods=["GET", "POST"])
    def forgot_password():
        reset_pending = bool(session.get("reset_pending"))
        reset_verified = bool(session.get("reset_verified"))

        if request.method == "POST":
            action = request.form.get("action", "request_reset")

            if action == "request_reset":
                identifier = request.form.get("identifier", "").strip()
                phone = normalize_phone(identifier)
                if "@" in identifier:
                    user = q_one("SELECT * FROM users WHERE email=%s", (identifier.lower(),))
                    if user:
                        phone = user.get("phone")
                elif PHONE_RE.match(phone):
                    user = q_one("SELECT * FROM users WHERE phone=%s", (phone,))
                else:
                    user = None

                if not user:
                    flash("No account uses that email or phone number.", "error")
                    return render_template("forgot_password.html", reset_pending=False)
                if not user.get("phone"):
                    flash("This account does not have a phone number for password recovery.", "error")
                    return render_template("forgot_password.html", reset_pending=False)

                phone = normalize_phone(user["phone"])
                now = int(time.time())
                if now - int(session.get("reset_last_sent", 0)) < 60:
                    flash("Please wait before requesting another OTP.", "error")
                    return render_template("forgot_password.html", reset_pending=True, reset_verified=False)
                if not demo_otp_enabled():
                    flash("Password recovery demo OTP mode is disabled. Configure the production authentication service.", "error")
                    return render_template("forgot_password.html", reset_pending=False)
                create_demo_otp(phone, "reset")

                session["reset_pending"] = True
                session["reset_verified"] = False
                session["reset_user_id"] = user["id"]
                session["reset_phone"] = phone
                session["reset_last_sent"] = now
                session["reset_attempts"] = 0
                flash("A 6-digit demo recovery OTP was generated. Check the VS Code terminal.", "success")
                return render_template("forgot_password.html", reset_pending=True, reset_verified=False)

            if action == "verify_reset_otp":
                otp = re.sub(r"[^0-9]", "", request.form.get("otp", ""))
                phone = session.get("reset_phone")
                if not session.get("reset_pending") or not phone:
                    flash("Request a new recovery OTP first.", "error")
                    return render_template("forgot_password.html", reset_pending=False)
                if not demo_otp_enabled():
                    flash("Password recovery demo OTP mode is disabled.", "error")
                    return render_template("forgot_password.html", reset_pending=False)
                valid, error = verify_demo_otp(otp, "reset")
                if not valid:
                    flash(error, "error")
                    if "expired" in (error or "") or "too many" in (error or "").lower():
                        return render_template("forgot_password.html", reset_pending=False)
                    return render_template("forgot_password.html", reset_pending=True)
                session["reset_verified"] = True
                return render_template("forgot_password.html", reset_pending=True, reset_verified=True)

            if action == "reset_password":
                if not session.get("reset_verified"):
                    flash("Verify the recovery OTP first.", "error")
                    return render_template("forgot_password.html", reset_pending=False)
                password = request.form.get("password", "")
                confirm = request.form.get("confirm", "")
                if len(password) < 8:
                    flash("Password must be at least 8 characters.", "error")
                    return render_template("forgot_password.html", reset_pending=True, reset_verified=True)
                if password != confirm:
                    flash("The two passwords do not match.", "error")
                    return render_template("forgot_password.html", reset_pending=True, reset_verified=True)
                uid = session.get("reset_user_id")
                run("UPDATE users SET password_hash=%s WHERE id=%s",
                    (generate_password_hash(password), uid))
                audit_event("password_reset", uid, "Password reset through phone OTP")
                commit()
                session.pop("reset_pending", None)
                session.pop("reset_verified", None)
                session.pop("reset_user_id", None)
                session.pop("reset_phone", None)
                flash("Password changed successfully. Log in with your new password.", "success")
                return redirect(url_for("login"))

        return render_template("forgot_password.html", reset_pending=reset_pending,
                               reset_verified=reset_verified)

    # ---------- student pages ----------
    @app.route("/dashboard")
    @login_required("student")
    def dashboard():
        uid = g.user["id"]
        listing = q_one("SELECT * FROM listings WHERE user_id=%s", (uid,))
        matches = []
        if listing and listing["status"] == "active":
            matches = find_matches(listing, g.user["gender"])
        requests_ = q_all("""
            SELECT r.*, ru.name AS requester_name, ru.email AS requester_email,
                        tu.name AS target_name,    tu.email AS target_email
              FROM exchange_requests r
              JOIN users ru ON ru.id = r.requester_id
              JOIN users tu ON tu.id = r.target_id
             WHERE r.requester_id=%s OR r.target_id=%s
             ORDER BY r.created_at DESC""", (uid, uid))
        busy = set()
        for r in requests_:
            if r["status"] in OPEN_STATES:
                busy.add(r["target_id"] if r["requester_id"] == uid else r["requester_id"])
        return render_template("dashboard.html", listing=listing, matches=matches,
                               requests=requests_, busy=busy)

    @app.post("/account/password")
    @login_required()
    def update_password():
        current_password = request.form.get("current_password", "")
        new_password = request.form.get("new_password", "")
        confirm_password = request.form.get("confirm_password", "")
        user = q_one("SELECT password_hash FROM users WHERE id=%s", (g.user["id"],))
        if not user or not check_password_hash(user["password_hash"], current_password):
            flash("Current password is incorrect.", "error")
            return redirect(url_for("dashboard"))
        if len(new_password) < 8:
            flash("New password must be at least 8 characters.", "error")
            return redirect(url_for("dashboard"))
        if new_password != confirm_password:
            flash("The two new passwords do not match.", "error")
            return redirect(url_for("dashboard"))
        run("UPDATE users SET password_hash=%s WHERE id=%s",
            (generate_password_hash(new_password), g.user["id"]))
        audit_event("password_changed", g.user["id"], "Password changed from account page")
        commit()
        flash("Password changed successfully.", "success")
        return redirect(url_for("dashboard"))

    @app.post("/account/email")
    @login_required()
    def update_email():
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        user = q_one("SELECT password_hash FROM users WHERE id=%s", (g.user["id"],))
        if not user or not check_password_hash(user["password_hash"], password):
            flash("Password is incorrect.", "error")
            return redirect(url_for("dashboard"))
        if not EMAIL_RE.match(email) or len(email) > 150:
            flash("Enter a valid email address.", "error")
            return redirect(url_for("dashboard"))
        try:
            run("UPDATE users SET email=%s,email_verified=FALSE WHERE id=%s", (email, g.user["id"]))
            audit_event("email_changed", g.user["id"], "Email address changed")
            commit()
            flash("Email address updated. Verification will be required before it is trusted.", "success")
        except pymysql.err.IntegrityError:
            rollback()
            flash("That email address is already used by another account.", "error")
        return redirect(url_for("dashboard"))

    @app.post("/account/phone")
    @login_required()
    def update_phone():
        phone = normalize_phone(request.form.get("phone", ""))
        if not PHONE_RE.match(phone):
            flash("Enter a valid 10-digit Indian phone number or an international number starting with +.", "error")
            return redirect(url_for("dashboard"))
        try:
            run("UPDATE users SET phone=%s,phone_verified=FALSE WHERE id=%s", (phone, g.user["id"]))
            commit()
            flash("Phone number saved. You can now use it for OTP login.", "success")
        except pymysql.err.IntegrityError:
            rollback()
            flash("This phone number is already used by another account.", "error")
        return redirect(url_for("dashboard"))

    @app.route("/my-room", methods=["GET", "POST"])
    @login_required("student")
    def my_room():
        uid = g.user["id"]
        existing = q_one("SELECT * FROM listings WHERE user_id=%s", (uid,))
        if existing and existing["status"] == "locked":
            flash("A swap is waiting for admin approval, so your room cannot be edited right now.", "error")
            return redirect(url_for("dashboard"))
        form = existing or {}
        if request.method == "POST":
            v, errors = parse_listing_form(request.form)
            if errors:
                for e in errors:
                    flash(e, "error")
                form = v
            else:
                if existing:
                    run("""UPDATE listings SET hostel=%(hostel)s, block=%(block)s,
                           room_number=%(room_number)s, room_type=%(room_type)s,
                           want_hostel=%(want_hostel)s, want_block=%(want_block)s,
                           want_room_number=%(want_room_number)s, want_room_type=%(want_room_type)s,
                           status='active' WHERE user_id=%(uid)s""", {**v, "uid": uid})
                    cancel_open_peer_requests(uid)      # old requests no longer fit
                else:
                    run("""INSERT INTO listings (user_id,hostel,block,room_number,room_type,
                           want_hostel,want_block,want_room_number,want_room_type)
                           VALUES (%(uid)s,%(hostel)s,%(block)s,%(room_number)s,%(room_type)s,
                           %(want_hostel)s,%(want_block)s,%(want_room_number)s,%(want_room_type)s)""",
                        {**v, "uid": uid})
                commit()
                flash("Your room and wish are saved.", "success")
                return redirect(url_for("dashboard"))
        return render_template("my_room.html", form=form, hostels=HOSTELS,
                               blocks=BLOCKS, room_types=ROOM_TYPES)

    @app.post("/my-room/withdraw")
    @login_required("student")
    def withdraw():
        uid = g.user["id"]
        l = q_one("SELECT * FROM listings WHERE user_id=%s", (uid,))
        if not l or l["status"] != "active":
            flash("There is no active listing to withdraw.", "error")
        else:
            run("UPDATE listings SET status='withdrawn' WHERE user_id=%s", (uid,))
            cancel_open_peer_requests(uid)
            commit()
            flash("Your listing is withdrawn. Save your room again to look for swaps.", "success")
        return redirect(url_for("dashboard"))

    @app.route("/browse")
    @login_required("student")
    def browse():
        rows = q_all("""SELECT l.*, u.name FROM listings l JOIN users u ON u.id = l.user_id
                        WHERE l.status='active' AND l.user_id <> %s
                        ORDER BY l.updated_at DESC""", (g.user["id"],))
        return render_template("browse.html", rows=rows)

    # ---------- exchange requests ----------
    @app.post("/request/send")
    @login_required("student")
    def send_request():
        try:
            target_id = int(request.form.get("target_id", ""))
        except ValueError:
            abort(400, "Invalid student.")
        uid = g.user["id"]
        mine = q_one("SELECT * FROM listings WHERE user_id=%s", (uid,))
        if not mine or mine["status"] != "active":
            flash("Save your room first (and make sure it is active).", "error")
            return redirect(url_for("my_room"))
        match = next((m for m in find_matches(mine, g.user["gender"])
                      if m["user_id"] == target_id), None)
        if not match:
            flash("That student is not a mutual match any more.", "error")
            return redirect(url_for("dashboard"))
        dup = q_one("""SELECT id FROM exchange_requests WHERE status IN ('pending_peer','pending_admin')
                       AND ((requester_id=%s AND target_id=%s) OR (requester_id=%s AND target_id=%s))""",
                    (uid, target_id, target_id, uid))
        if dup:
            flash("There is already an open request between you two.", "error")
            return redirect(url_for("dashboard"))
        run("""INSERT INTO exchange_requests (requester_id,target_id,requester_room,target_room)
               VALUES (%s,%s,%s,%s)""", (uid, target_id, room_key(mine), room_key(match)))
        commit()
        flash(f"Request sent to {match['name']}. They must accept it next.", "success")
        return redirect(url_for("dashboard"))

    @app.post("/request/<int:rid>/respond")
    @login_required("student")
    def respond_request(rid: int):
        action = request.form.get("action")
        if action not in ("accept", "reject"):
            abort(400)
        req = q_one("SELECT * FROM exchange_requests WHERE id=%s FOR UPDATE", (rid,))
        if not req or req["target_id"] != g.user["id"] or req["status"] != "pending_peer":
            rollback()
            flash("This request is not waiting for your answer.", "error")
            return redirect(url_for("dashboard"))
        a, b = req["requester_id"], req["target_id"]
        if action == "reject":
            run("UPDATE exchange_requests SET status='rejected_by_peer' WHERE id=%s", (rid,))
            commit()
            flash("Request declined.", "success")
            return redirect(url_for("dashboard"))

        rows = {r["user_id"]: r for r in q_all(
            "SELECT * FROM listings WHERE user_id IN (%s,%s) ORDER BY user_id FOR UPDATE", (a, b))}
        ok = (a in rows and b in rows
              and rows[a]["status"] == "active" and rows[b]["status"] == "active"
              and room_key(rows[a]) == req["requester_room"]
              and room_key(rows[b]) == req["target_room"])
        if not ok:
            run("UPDATE exchange_requests SET status='cancelled' WHERE id=%s", (rid,))
            commit()
            flash("One of the rooms changed or is no longer free, so this request was cancelled.", "error")
            return redirect(url_for("dashboard"))
        run("UPDATE listings SET status='locked' WHERE user_id IN (%s,%s)", (a, b))
        run("UPDATE exchange_requests SET status='pending_admin' WHERE id=%s", (rid,))
        run("""UPDATE exchange_requests SET status='cancelled'
               WHERE status='pending_peer' AND id<>%s
                 AND (requester_id IN (%s,%s) OR target_id IN (%s,%s))""", (rid, a, b, a, b))
        commit()
        flash("Accepted. The hostel admin will now approve the swap.", "success")
        return redirect(url_for("dashboard"))

    @app.post("/request/<int:rid>/cancel")
    @login_required("student")
    def cancel_request(rid: int):
        uid = g.user["id"]
        req = q_one("SELECT * FROM exchange_requests WHERE id=%s FOR UPDATE", (rid,))
        allowed = req and (
            (req["status"] == "pending_peer" and req["requester_id"] == uid) or
            (req["status"] == "pending_admin" and uid in (req["requester_id"], req["target_id"])))
        if not allowed:
            rollback()
            flash("You cannot cancel this request.", "error")
            return redirect(url_for("dashboard"))
        if req["status"] == "pending_admin":
            run("SELECT id FROM listings WHERE user_id IN (%s,%s) ORDER BY user_id FOR UPDATE",
                (req["requester_id"], req["target_id"]))
            run("UPDATE listings SET status='active' WHERE status='locked' AND user_id IN (%s,%s)",
                (req["requester_id"], req["target_id"]))
        run("UPDATE exchange_requests SET status='cancelled' WHERE id=%s", (rid,))
        commit()
        flash("Request cancelled.", "success")
        return redirect(url_for("dashboard"))

    # ---------- admin ----------
    @app.route("/admin")
    @login_required("admin")
    def admin_panel():
        base = """SELECT r.*, ru.name AS requester_name, ru.email AS requester_email,
                         tu.name AS target_name, tu.email AS target_email
                    FROM exchange_requests r
                    JOIN users ru ON ru.id = r.requester_id
                    JOIN users tu ON tu.id = r.target_id """
        pending = q_all(base + "WHERE r.status='pending_admin' ORDER BY r.updated_at")
        history = q_all(base + "WHERE r.status IN ('approved','rejected_by_admin') "
                               "ORDER BY r.updated_at DESC LIMIT 20")
        return render_template("admin.html", pending=pending, history=history)

    @app.post("/admin/request/<int:rid>/decide")
    @login_required("admin")
    def admin_decide(rid: int):
        action = request.form.get("action")
        note = request.form.get("note", "").strip()[:255] or None
        if action not in ("approve", "reject"):
            abort(400)
        req = q_one("SELECT * FROM exchange_requests WHERE id=%s FOR UPDATE", (rid,))
        if not req or req["status"] != "pending_admin":
            rollback()
            flash("This request is not waiting for approval.", "error")
            return redirect(url_for("admin_panel"))
        a, b = req["requester_id"], req["target_id"]
        rows = {r["user_id"]: r for r in q_all(
            "SELECT * FROM listings WHERE user_id IN (%s,%s) ORDER BY user_id FOR UPDATE", (a, b))}
        valid = (a in rows and b in rows
                 and rows[a]["status"] == "locked" and rows[b]["status"] == "locked"
                 and room_key(rows[a]) == req["requester_room"]
                 and room_key(rows[b]) == req["target_room"])

        if action == "approve" and valid:
            la, lb = rows[a], rows[b]
            for uid, new in ((a, lb), (b, la)):
                run("""UPDATE listings SET hostel=%s, block=%s, room_number=%s, room_type=%s,
                       want_hostel=NULL, want_block=NULL, want_room_number=NULL,
                       want_room_type=NULL, status='swapped' WHERE user_id=%s""",
                    (new["hostel"], new["block"], new["room_number"], new["room_type"], uid))
            run("UPDATE exchange_requests SET status='approved', admin_id=%s, admin_note=%s WHERE id=%s",
                (g.user["id"], note, rid))
            flash("Swap approved. Both students now hold each other's rooms.", "success")
        else:
            if action == "approve":          # approve was clicked but data is stale
                note = note or "Rooms changed before approval."
                flash("The rooms changed, so the request was rejected instead.", "error")
            else:
                flash("Request rejected.", "success")
            run("UPDATE listings SET status='active' WHERE status='locked' AND user_id IN (%s,%s)", (a, b))
            run("UPDATE exchange_requests SET status='rejected_by_admin', admin_id=%s, admin_note=%s WHERE id=%s",
                (g.user["id"], note, rid))
        commit()
        return redirect(url_for("admin_panel"))


# ================================== CLI =======================================
def register_cli(app: Flask) -> None:
    @app.cli.command("init-db")
    def init_db():
        """Create the database and tables from schema.sql."""
        with open(os.path.join(APP_DIR, "schema.sql"), encoding="utf-8") as fh:
            lines = [ln for ln in fh.read().splitlines() if not ln.strip().startswith("--")]
        statements = [s.strip() for s in "\n".join(lines).split(";") if s.strip()]
        c = app.config
        conn = pymysql.connect(host=c["DB_HOST"], port=c["DB_PORT"], user=c["DB_USER"],
                               password=c["DB_PASSWORD"], charset="utf8mb4", autocommit=True)
        with conn.cursor() as cur:
            for s in statements:
                cur.execute(s)
            cur.execute("USE ghs_room_exchange")
            cur.execute("SELECT COUNT(*) AS count FROM information_schema.COLUMNS "
                        "WHERE TABLE_SCHEMA='ghs_room_exchange' "
                        "AND TABLE_NAME='users' AND COLUMN_NAME='phone'")
            if cur.fetchone()[0] == 0:
                cur.execute("ALTER TABLE users ADD COLUMN phone VARCHAR(20) NULL AFTER email")
            cur.execute("SELECT COUNT(*) AS count FROM information_schema.STATISTICS "
                        "WHERE TABLE_SCHEMA='ghs_room_exchange' "
                        "AND TABLE_NAME='users' AND INDEX_NAME='phone'")
            if cur.fetchone()[0] == 0:
                cur.execute("CREATE UNIQUE INDEX phone ON users(phone)")
            for column, definition in (
                ("email_verified", "BOOLEAN NOT NULL DEFAULT FALSE"),
                ("phone_verified", "BOOLEAN NOT NULL DEFAULT FALSE"),
            ):
                cur.execute("SELECT COUNT(*) AS count FROM information_schema.COLUMNS "
                            "WHERE TABLE_SCHEMA='ghs_room_exchange' "
                            "AND TABLE_NAME='users' AND COLUMN_NAME=%s", (column,))
                if cur.fetchone()[0] == 0:
                    cur.execute(f"ALTER TABLE users ADD COLUMN {column} {definition}")
        conn.close()
        click.echo("Database and tables are ready.")

    @app.cli.command("backup-db")
    @click.option("--output", default="backups", help="Backup directory")
    def backup_db(output):
        """Export the database tables to a timestamped JSON backup."""
        os.makedirs(output, exist_ok=True)
        timestamp = time.strftime("%Y%m%d-%H%M%S")
        path = os.path.join(output, f"ghs-room-exchange-{timestamp}.json")
        tables = ("users", "listings", "exchange_requests", "audit_events")
        backup = {"created_at": timestamp, "tables": {}}
        for table in tables:
            with get_db().cursor() as cur:
                cur.execute(f"SELECT * FROM {table}")
                rows = cur.fetchall()
            backup["tables"][table] = rows
        import json
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(backup, fh, default=str, ensure_ascii=False, indent=2)
        click.echo(f"Backup created: {path}")

    @app.cli.command("create-admin")
    @click.option("--name", prompt="Admin name")
    @click.option("--email", prompt="Admin email")
    @click.password_option()
    def create_admin(name, email, password):
        """Create (or promote) a hostel-admin account."""
        email = email.strip().lower()
        if len(password) < 8:
            raise click.ClickException("Password must be at least 8 characters.")
        if q_one("SELECT id FROM users WHERE email=%s", (email,)):
            raise click.ClickException("That email already has an account.")
        run("INSERT INTO users (name,email,password_hash,gender,role) VALUES (%s,%s,%s,'Other','admin')",
            (name.strip(), email, generate_password_hash(password)))
        commit()
        click.echo(f"Admin {email} created.")


app = create_app()

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 80)),
            debug=os.environ.get("FLASK_DEBUG", "0") == "1")
