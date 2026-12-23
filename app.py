from __future__ import annotations

from datetime import datetime
from decimal import Decimal, InvalidOperation
from functools import wraps
import logging
import re
import secrets
from typing import Any, Callable, Dict, List, Optional, Tuple
from urllib.parse import urlparse

from flask import (
    Flask,
    abort,
    flash,
    g,
    jsonify,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
from werkzeug.exceptions import HTTPException
from werkzeug.security import check_password_hash, generate_password_hash

from config import Config
from db import (
    BookingStateError,
    DatabaseError,
    DuplicateEntityError,
    DynamoDBRepository,
    InsufficientSeatsError,
    NotFoundError,
    SeatAlreadyBookedError,
)
from notifications import NotificationService

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
logger = logging.getLogger(__name__)

EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}$")
SEAT_ID_RE = re.compile(r"^([A-L])([1-9]|1[0-2])$")
VALID_CERTIFICATES = {"G", "PG", "PG-13", "R", "NC-17", "U", "UA", "A"}


def _safe_next_url(target: Optional[str]) -> str:
    if not target:
        return url_for("index")
    parsed = urlparse(target)
    if parsed.scheme or parsed.netloc or not target.startswith("/") or target.startswith("//"):
        return url_for("index")
    return target


def _is_safe_url(value: str) -> bool:
    if not value:
        return True
    if value.startswith("/"):
        return not value.startswith("//")
    parsed = urlparse(value)
    return parsed.scheme in {"http", "https"} and bool(parsed.netloc)


def _format_show_datetime(value: str) -> str:
    if not value:
        return ""
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return dt.strftime("%a, %b %d, %Y · %I:%M %p")
    except ValueError:
        return value.replace("T", " ")


def _validate_movie_payload(payload: Dict[str, Any]) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    title = str(payload.get("title", "")).strip()
    genre = str(payload.get("genre", "")).strip()
    language = str(payload.get("language", "")).strip()
    certificate = str(payload.get("certificate", "PG-13")).strip().upper()
    rating = str(payload.get("rating", "")).strip() or "N/A"
    description = str(payload.get("description", "")).strip()
    poster_url = str(payload.get("poster_url", "")).strip()
    release_date = str(payload.get("release_date", "")).strip()

    cities_raw = payload.get("cities", [])
    if isinstance(cities_raw, str):
        cities = [c.strip() for c in cities_raw.split(",") if c.strip()]
    elif isinstance(cities_raw, list):
        cities = [str(c).strip() for c in cities_raw if str(c).strip()]
    else:
        cities = []

    if not title or len(title) > 120:
        return None, "Title is required and must be 120 characters or fewer."
    if not genre or len(genre) > 80:
        return None, "Genre is required and must be 80 characters or fewer."
    if not language or len(language) > 40:
        return None, "Language is required and must be 40 characters or fewer."
    if certificate not in VALID_CERTIFICATES:
        return None, f"Certificate must be one of: {', '.join(sorted(VALID_CERTIFICATES))}."
    if not description or len(description) > 1500:
        return None, "Description is required and must be 1500 characters or fewer."
    if not _is_safe_url(poster_url):
        return None, "Poster URL must start with http://, https://, or /."
    if release_date:
        try:
            datetime.strptime(release_date, "%Y-%m-%d")
        except ValueError:
            return None, "Release date must be in YYYY-MM-DD format."
    try:
        duration_mins = int(payload.get("duration_mins", 0))
    except (TypeError, ValueError):
        return None, "Duration must be a whole number of minutes."
    if duration_mins < 15 or duration_mins > 480:
        return None, "Duration must be between 15 and 480 minutes."

    if rating != "N/A":
        try:
            r_val = float(rating)
            if r_val < 0 or r_val > 10:
                return None, "Rating must be between 0 and 10."
            rating = f"{r_val:.1f}"
        except ValueError:
            return None, "Rating must be a number between 0 and 10."

    return {
        "title": title,
        "genre": genre,
        "language": language,
        "duration_mins": duration_mins,
        "certificate": certificate,
        "rating": rating,
        "description": description,
        "poster_url": poster_url,
        "release_date": release_date,
        "cities": cities,
    }, None


def _validate_show_payload(payload: Dict[str, Any]) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    movie_id = str(payload.get("movie_id", "")).strip()
    city = str(payload.get("city", "")).strip()
    theater = str(payload.get("theater", "")).strip()
    screen = str(payload.get("screen", "")).strip()
    show_datetime = str(payload.get("show_datetime", "")).strip()

    if not movie_id:
        return None, "Please select a movie."
    if not city or len(city) > 60:
        return None, "City is required and must be 60 characters or fewer."
    if not theater or len(theater) > 100:
        return None, "Theater name is required and must be 100 characters or fewer."
    if not screen or len(screen) > 40:
        return None, "Screen name is required and must be 40 characters or fewer."
    try:
        dt = datetime.fromisoformat(show_datetime)
        normalized_dt = dt.strftime("%Y-%m-%dT%H:%M")
    except ValueError:
        return None, "Show date & time must be a valid ISO date/time (YYYY-MM-DDTHH:MM)."

    try:
        price = Decimal(str(payload.get("price", ""))).quantize(Decimal("0.01"))
    except (InvalidOperation, TypeError, ValueError):
        return None, "Price must be a valid monetary amount."
    if price <= 0 or price > Decimal("999.99"):
        return None, "Price must be between 0.01 and 999.99."

    try:
        rows = int(payload.get("rows", 0))
        cols = int(payload.get("cols", 0))
    except (TypeError, ValueError):
        return None, "Rows and columns must be whole numbers."
    if rows < 1 or rows > 12 or cols < 1 or cols > 12:
        return None, "Rows and columns must each be between 1 and 12."

    return {
        "movie_id": movie_id,
        "city": city,
        "theater": theater,
        "screen": screen,
        "show_datetime": normalized_dt,
        "price": price,
        "rows": rows,
        "cols": cols,
    }, None


def _validate_seat_selection(
    raw_seats: Any,
    rows: int,
    cols: int,
    max_seats: int = Config.MAX_SEATS_PER_BOOKING,
) -> Tuple[Optional[List[str]], Optional[str]]:
    if not isinstance(raw_seats, list) or len(raw_seats) == 0:
        return None, "Please select at least one seat."
    cleaned: List[str] = []
    seen = set()
    for entry in raw_seats:
        seat_id = str(entry).strip().upper()
        match = SEAT_ID_RE.match(seat_id)
        if not match:
            return None, f"Invalid seat identifier: {seat_id}."
        row_idx = ord(match.group(1)) - ord("A")
        col_idx = int(match.group(2)) - 1
        if row_idx >= rows or col_idx >= cols:
            return None, f"Seat {seat_id} does not exist for this show."
        if seat_id not in seen:
            seen.add(seat_id)
            cleaned.append(seat_id)
    if len(cleaned) > max_seats:
        return None, f"You can book at most {max_seats} seats per transaction."
    return sorted(cleaned), None


def _build_seat_layout(rows: int, cols: int, booked_seats: List[str]) -> List[Dict[str, Any]]:
    booked_set = set(booked_seats)
    layout: List[Dict[str, Any]] = []
    for r in range(rows):
        row_letter = chr(ord("A") + r)
        seats = []
        for c in range(1, cols + 1):
            seat_id = f"{row_letter}{c}"
            seats.append({"id": seat_id, "col": c, "booked": seat_id in booked_set})
        layout.append({"row": row_letter, "seats": seats})
    return layout


def create_app(
    db: Optional[DynamoDBRepository] = None,
    notifier: Optional[NotificationService] = None,
    test_config: Optional[Dict[str, Any]] = None,
) -> Flask:
    application = Flask(__name__)
    application.config.from_object(Config)
    if not application.config.get("SECRET_KEY"):
        application.config["SECRET_KEY"] = secrets.token_hex(32)
        logger.warning("FLASK_SECRET_KEY is not set; using an ephemeral secret key.")
    if test_config:
        application.config.update(test_config)

    application.extensions["db"] = db or DynamoDBRepository(region_name=application.config["AWS_REGION"])
    application.extensions["notifier"] = notifier or NotificationService(
        region_name=application.config["AWS_REGION"],
        topic_arn=application.config["SNS_TOPIC_ARN"],
    )

    def get_db() -> DynamoDBRepository:
        return application.extensions["db"]

    def get_notifier() -> NotificationService:
        return application.extensions["notifier"]

    def get_csrf_token() -> str:
        token = session.get("_csrf_token")
        if not token:
            token = secrets.token_urlsafe(32)
            session["_csrf_token"] = token
        return token

    def verify_csrf() -> bool:
        expected = session.get("_csrf_token", "")
        provided = (
            request.headers.get("X-CSRF-Token")
            or request.form.get("csrf_token")
            or ""
        )
        return bool(expected and provided and secrets.compare_digest(expected, provided))

    @application.before_request
    def load_current_user() -> None:
        g.user = None
        user_email = session.get("user_email")
        if user_email:
            g.user = {
                "email": user_email,
                "name": session.get("user_name", ""),
                "role": session.get("user_role", "user"),
            }
        if request.method in {"POST", "PUT", "PATCH", "DELETE"} and not application.config.get("WTF_CSRF_DISABLED"):
            if not verify_csrf():
                if request.path.startswith("/api/"):
                    return jsonify({"error": "Invalid or missing CSRF token. Please refresh the page."}), 400
                flash("Your session expired or the form token was invalid. Please try again.", "error")
                return redirect(request.referrer or url_for("index"))

    @application.after_request
    def add_security_headers(response):
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        return response

    @application.context_processor
    def inject_globals():
        return {
            "csrf_token": get_csrf_token(),
            "current_user": g.get("user"),
            "max_seats_per_booking": application.config["MAX_SEATS_PER_BOOKING"],
            "format_dt": _format_show_datetime,
        }

    def login_required(fn: Callable) -> Callable:
        @wraps(fn)
        def wrapper(*args, **kwargs):
            if not g.user:
                if request.path.startswith("/api/"):
                    return jsonify({"error": "Authentication required. Please log in."}), 401
                flash("Please sign in to continue.", "info")
                return redirect(url_for("login", next=request.full_path if request.query_string else request.path))
            return fn(*args, **kwargs)

        return wrapper

    def admin_required(fn: Callable) -> Callable:
        @wraps(fn)
        def wrapper(*args, **kwargs):
            if not g.user:
                if request.path.startswith("/api/"):
                    return jsonify({"error": "Authentication required."}), 401
                return redirect(url_for("login", next=request.path))
            if g.user.get("role") != "admin":
                if request.path.startswith("/api/"):
                    return jsonify({"error": "Admin privileges required."}), 403
                abort(403)
            return fn(*args, **kwargs)

        return wrapper

    def _is_api_request() -> bool:
        return request.path.startswith("/api/")

    @application.errorhandler(HTTPException)
    def handle_http_exception(exc: HTTPException):
        if _is_api_request():
            return jsonify({"error": exc.description or exc.name}), exc.code
        return render_template("error.html", code=exc.code, title=exc.name, message=exc.description), exc.code

    @application.errorhandler(DatabaseError)
    def handle_database_error(exc: DatabaseError):
        logger.error("Database error: %s", exc)
        if _is_api_request():
            return jsonify({"error": str(exc)}), 500
        return render_template("error.html", code=500, title="Database Error", message=str(exc)), 500

    @application.errorhandler(Exception)
    def handle_unexpected_error(exc: Exception):
        logger.exception("Unhandled exception: %s", exc)
        if _is_api_request():
            return jsonify({"error": "An unexpected server error occurred."}), 500
        return (
            render_template(
                "error.html",
                code=500,
                title="Internal Server Error",
                message="Something went wrong on our side. Please try again shortly.",
            ),
            500,
        )

    # ------------------------------------------------------------------
    # Health & Public Catalog Routes
    # ------------------------------------------------------------------
    @application.get("/health")
    def health():
        return jsonify({"status": "ok", "service": "movie-magic"}), 200

    @application.get("/")
    def index():
        query = request.args.get("q", "").strip()
        city = request.args.get("city", "").strip()
        genre = request.args.get("genre", "").strip()

        movies, all_cities, all_genres = get_db().search_movies(query=query, city=city, genre=genre)
        return render_template(
            "index.html",
            movies=movies,
            cities=all_cities,
            genres=all_genres,
            selected_query=query,
            selected_city=city,
            selected_genre=genre,
        )

    @application.get("/api/movies")
    def api_movies():
        query = request.args.get("q", "").strip()
        city = request.args.get("city", "").strip()
        genre = request.args.get("genre", "").strip()
        movies, all_cities, all_genres = get_db().search_movies(query=query, city=city, genre=genre)
        return jsonify({"movies": movies, "cities": all_cities, "genres": all_genres})

    @application.get("/movies/<movie_id>")
    def movie_detail(movie_id: str):
        movie = get_db().get_movie(movie_id)
        if not movie:
            abort(404, description="Movie not found.")

        selected_city = request.args.get("city", "").strip()
        all_shows = get_db().list_shows_for_movie(movie_id)
        show_cities = sorted({s["city"] for s in all_shows if s.get("city")})
        filtered_shows = (
            [s for s in all_shows if s["city"].lower() == selected_city.lower()]
            if selected_city
            else all_shows
        )
        return render_template(
            "movie_detail.html",
            movie=movie,
            shows=filtered_shows,
            cities=show_cities,
            selected_city=selected_city,
        )

    @application.get("/shows/<show_id>/seats")
    def show_seats(show_id: str):
        show = get_db().get_show(show_id)
        if not show:
            abort(404, description="Show not found.")
        movie = get_db().get_movie(show["movie_id"])
        booked_seats = get_db().get_booked_seats(show_id)
        seat_layout = _build_seat_layout(int(show["rows"]), int(show["cols"]), booked_seats)
        return render_template(
            "show_seats.html",
            show=show,
            movie=movie,
            seat_layout=seat_layout,
            booked_seats=booked_seats,
        )

    @application.get("/api/shows/<show_id>/seats")
    def api_show_seats(show_id: str):
        show = get_db().get_show(show_id)
        if not show:
            return jsonify({"error": "Show not found."}), 404
        booked_seats = get_db().get_booked_seats(show_id)
        return jsonify(
            {
                "show_id": show_id,
                "rows": int(show["rows"]),
                "cols": int(show["cols"]),
                "price": float(show["price"]),
                "available_seats": int(show["available_seats"]),
                "total_seats": int(show["total_seats"]),
                "booked_seats": booked_seats,
            }
        )

    # ------------------------------------------------------------------
    # Authentication Routes
    # ------------------------------------------------------------------
    @application.route("/register", methods=["GET", "POST"])
    def register():
        if g.user:
            return redirect(url_for("index"))

        if request.method == "POST":
            name = request.form.get("name", "").strip()
            email = request.form.get("email", "").strip().lower()
            password = request.form.get("password", "")
            confirm_password = request.form.get("confirm_password", "")

            if not name or len(name) < 2 or len(name) > 80:
                flash("Full name must be between 2 and 80 characters.", "error")
                return render_template("register.html", name=name, email=email), 400
            if not EMAIL_RE.match(email):
                flash("Please enter a valid email address.", "error")
                return render_template("register.html", name=name, email=email), 400
            if len(password) < 8:
                flash("Password must be at least 8 characters long.", "error")
                return render_template("register.html", name=name, email=email), 400
            if password != confirm_password:
                flash("Passwords do not match.", "error")
                return render_template("register.html", name=name, email=email), 400

            password_hash = generate_password_hash(password, method="pbkdf2:sha256:600000")

            try:
                user = get_db().create_user(
                    email=email,
                    name=name,
                    password_hash=password_hash,
                    role="user",
                )
            except DuplicateEntityError:
                flash("An account with this email already exists. Please sign in.", "error")
                return render_template("register.html", name=name, email=email), 409

            # Subscribe email to SNS topic with per-user filter policy
            sub_result = get_notifier().subscribe_user(email)
            if sub_result.get("subscription_arn"):
                try:
                    get_db().update_user_sns_arn(email, sub_result["subscription_arn"])
                except DatabaseError:
                    logger.warning("Could not persist SNS subscription ARN for %s", email)

            session.clear()
            session.permanent = True
            session["user_email"] = user["email"]
            session["user_name"] = user["name"]
            session["user_role"] = user["role"]
            get_csrf_token()

            if sub_result["status"] == "pending":
                flash(
                    "Account created! Check your inbox and confirm the AWS SNS email subscription to receive your booking confirmations.",
                    "info",
                )
            elif sub_result["status"] == "confirmed":
                flash("Account created and email notifications are active!", "success")
            else:
                flash(f"Account created! Note: {sub_result['message']}", "info")

            return redirect(url_for("index"))

        return render_template("register.html")

    @application.route("/login", methods=["GET", "POST"])
    def login():
        if g.user:
            return redirect(url_for("index"))

        next_url = _safe_next_url(request.args.get("next") or request.form.get("next"))
        if request.method == "POST":
            email = request.form.get("email", "").strip().lower()
            password = request.form.get("password", "")

            if not EMAIL_RE.match(email) or not password:
                flash("Please enter a valid email and password.", "error")
                return render_template("login.html", email=email, next_url=next_url), 400

            user = get_db().get_user(email)
            if not user or not check_password_hash(user["password_hash"], password):
                flash("Invalid email or password.", "error")
                return render_template("login.html", email=email, next_url=next_url), 401

            session.clear()
            session.permanent = True
            session["user_email"] = user["email"]
            session["user_name"] = user["name"]
            session["user_role"] = user.get("role", "user")
            get_csrf_token()

            flash(f"Welcome back, {user['name']}!", "success")
            return redirect(next_url)

        return render_template("login.html", next_url=next_url)

    @application.post("/logout")
    @login_required
    def logout():
        session.clear()
        flash("You have been signed out.", "info")
        return redirect(url_for("index"))

    # ------------------------------------------------------------------
    # Booking & Notification Routes
    # ------------------------------------------------------------------
    @application.post("/api/bookings")
    @login_required
    def api_create_booking():
        payload = request.get_json(silent=True) or {}
        show_id = str(payload.get("show_id", "")).strip()
        if not show_id:
            return jsonify({"error": "Show ID is required."}), 400

        show = get_db().get_show(show_id)
        if not show:
            return jsonify({"error": "Show not found."}), 404

        seats, validation_error = _validate_seat_selection(
            payload.get("seats"),
            int(show["rows"]),
            int(show["cols"]),
            max_seats=application.config["MAX_SEATS_PER_BOOKING"],
        )
        if validation_error:
            return jsonify({"error": validation_error}), 400

        try:
            booking = get_db().create_booking_atomic(
                show_id=show_id,
                user_email=g.user["email"],
                user_name=g.user["name"],
                seat_ids=seats,
            )
        except SeatAlreadyBookedError as exc:
            return (
                jsonify(
                    {
                        "error": str(exc),
                        "conflict_seats": exc.seats,
                        "booked_seats": get_db().get_booked_seats(show_id),
                    }
                ),
                409,
            )
        except InsufficientSeatsError as exc:
            return jsonify({"error": str(exc)}), 409
        except NotFoundError as exc:
            return jsonify({"error": str(exc)}), 404

        notification = get_notifier().send_booking_confirmation(booking)
        return (
            jsonify(
                {
                    "booking": booking,
                    "notification": notification,
                    "redirect_url": url_for("bookings"),
                }
            ),
            201,
        )

    @application.get("/bookings")
    @login_required
    def bookings():
        user_bookings = get_db().list_bookings_for_user(g.user["email"])
        sns_status = get_notifier().get_subscription_status(g.user["email"])
        if sns_status.get("subscription_arn"):
            try:
                get_db().update_user_sns_arn(g.user["email"], sns_status["subscription_arn"])
            except DatabaseError:
                pass
        return render_template("bookings.html", bookings=user_bookings, sns_status=sns_status)

    @application.post("/api/bookings/<booking_id>/cancel")
    @login_required
    def api_cancel_booking(booking_id: str):
        try:
            cancelled = get_db().cancel_booking_atomic(booking_id, g.user["email"])
        except NotFoundError as exc:
            return jsonify({"error": str(exc)}), 404
        except BookingStateError as exc:
            return jsonify({"error": str(exc)}), 409

        notification = get_notifier().send_booking_cancellation(cancelled)
        return jsonify({"booking": cancelled, "notification": notification}), 200

    @application.post("/api/notifications/status")
    @login_required
    def api_notification_status():
        status = get_notifier().get_subscription_status(g.user["email"])
        if status.get("subscription_arn"):
            try:
                get_db().update_user_sns_arn(g.user["email"], status["subscription_arn"])
            except DatabaseError:
                pass
        return jsonify(status), 200

    @application.post("/api/notifications/subscribe")
    @login_required
    def api_notification_subscribe():
        result = get_notifier().subscribe_user(g.user["email"])
        if result.get("subscription_arn"):
            try:
                get_db().update_user_sns_arn(g.user["email"], result["subscription_arn"])
            except DatabaseError:
                pass
        return jsonify(result), 200

    # ------------------------------------------------------------------
    # Admin CRUD Routes
    # ------------------------------------------------------------------
    @application.get("/admin")
    @admin_required
    def admin_dashboard():
        movies = get_db().list_movies()
        shows = get_db().list_shows()
        stats = get_db().get_admin_stats()
        return render_template("admin.html", movies=movies, shows=shows, stats=stats)

    @application.post("/api/admin/movies")
    @admin_required
    def api_admin_create_movie():
        payload = request.get_json(silent=True) or {}
        cleaned, error = _validate_movie_payload(payload)
        if error:
            return jsonify({"error": error}), 400
        movie = get_db().create_movie(cleaned)
        return jsonify({"movie": movie}), 201

    @application.put("/api/admin/movies/<movie_id>")
    @admin_required
    def api_admin_update_movie(movie_id: str):
        payload = request.get_json(silent=True) or {}
        cleaned, error = _validate_movie_payload(payload)
        if error:
            return jsonify({"error": error}), 400
        try:
            movie = get_db().update_movie(movie_id, cleaned)
        except NotFoundError as exc:
            return jsonify({"error": str(exc)}), 404
        return jsonify({"movie": movie}), 200

    @application.delete("/api/admin/movies/<movie_id>")
    @admin_required
    def api_admin_delete_movie(movie_id: str):
        try:
            get_db().delete_movie(movie_id)
        except NotFoundError as exc:
            return jsonify({"error": str(exc)}), 404
        return jsonify({"deleted": True, "movie_id": movie_id}), 200

    @application.post("/api/admin/shows")
    @admin_required
    def api_admin_create_show():
        payload = request.get_json(silent=True) or {}
        cleaned, error = _validate_show_payload(payload)
        if error:
            return jsonify({"error": error}), 400
        try:
            show = get_db().create_show(cleaned)
        except NotFoundError as exc:
            return jsonify({"error": str(exc)}), 404
        return jsonify({"show": show}), 201

    @application.put("/api/admin/shows/<show_id>")
    @admin_required
    def api_admin_update_show(show_id: str):
        payload = request.get_json(silent=True) or {}
        cleaned, error = _validate_show_payload(payload)
        if error:
            return jsonify({"error": error}), 400
        try:
            show = get_db().update_show(show_id, cleaned)
        except NotFoundError as exc:
            return jsonify({"error": str(exc)}), 404
        except BookingStateError as exc:
            return jsonify({"error": str(exc)}), 409
        return jsonify({"show": show}), 200

    @application.delete("/api/admin/shows/<show_id>")
    @admin_required
    def api_admin_delete_show(show_id: str):
        try:
            get_db().delete_show(show_id)
        except NotFoundError as exc:
            return jsonify({"error": str(exc)}), 404
        return jsonify({"deleted": True, "show_id": show_id}), 200

    return application


app = create_app()

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=Config.PORT, debug=Config.DEBUG)
