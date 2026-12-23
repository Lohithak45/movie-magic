from __future__ import annotations

from decimal import Decimal
import json
import unittest
from unittest.mock import MagicMock, patch

from botocore.exceptions import ClientError
from werkzeug.security import generate_password_hash

from app import create_app
from db import (
    BookingStateError,
    DuplicateEntityError,
    DynamoDBRepository,
    NotFoundError,
    SeatAlreadyBookedError,
)
from notifications import NotificationService


class InMemoryRepo:
    def __init__(self):
        self.users = {}
        self.movies = {}
        self.shows = {}
        self.bookings = {}
        self.seats = {}  # (show_id, seat_id) -> booking_id

    def create_user(self, email, name, password_hash, role="user", sns_subscription_arn=""):
        e = email.strip().lower()
        if e in self.users:
            raise DuplicateEntityError("An account with this email already exists.")
        user = {
            "email": e,
            "user_id": f"u-{len(self.users)+1}",
            "name": name,
            "password_hash": password_hash,
            "role": role,
            "sns_subscription_arn": sns_subscription_arn,
        }
        self.users[e] = user
        return dict(user)

    def get_user(self, email):
        u = self.users.get(email.strip().lower())
        return dict(u) if u else None

    def update_user_sns_arn(self, email, subscription_arn):
        self.users[email.strip().lower()]["sns_subscription_arn"] = subscription_arn

    def list_movies(self):
        return list(self.movies.values())

    def search_movies(self, query=None, city=None, genre=None):
        movies = []
        all_cities = set()
        all_genres = set()
        for m in self.movies.values():
            copy = dict(m)
            cset = set(m.get("cities", []))
            for s in self.shows.values():
                if s["movie_id"] == m["movie_id"]:
                    cset.add(s["city"])
            copy["available_cities"] = sorted(cset)
            all_cities.update(cset)
            for g in m["genre"].split(","):
                all_genres.add(g.strip())
            if query and query.lower() not in (m["title"] + " " + m["description"]).lower():
                continue
            if city and city.lower() not in {c.lower() for c in copy["available_cities"]}:
                continue
            if genre and genre.lower() not in {g.strip().lower() for g in m["genre"].split(",")}:
                continue
            movies.append(copy)
        return movies, sorted(all_cities), sorted(all_genres)

    def get_movie(self, movie_id):
        m = self.movies.get(movie_id)
        return dict(m) if m else None

    def create_movie(self, data):
        mid = data.get("movie_id") or f"mov-{len(self.movies)+1}"
        item = dict(data, movie_id=mid, cities=list(data.get("cities", [])))
        self.movies[mid] = item
        return dict(item)

    def update_movie(self, movie_id, data):
        if movie_id not in self.movies:
            raise NotFoundError("Movie not found.")
        self.movies[movie_id] = dict(data, movie_id=movie_id)
        return dict(self.movies[movie_id])

    def delete_movie(self, movie_id):
        if movie_id not in self.movies:
            raise NotFoundError("Movie not found.")
        del self.movies[movie_id]
        for sid in [k for k, v in self.shows.items() if v["movie_id"] == movie_id]:
            self.delete_show(sid)

    def list_shows(self):
        return list(self.shows.values())

    def list_shows_for_movie(self, movie_id, city=None):
        shows = [dict(s) for s in self.shows.values() if s["movie_id"] == movie_id]
        if city:
            shows = [s for s in shows if s["city"].lower() == city.lower()]
        return shows

    def get_show(self, show_id):
        s = self.shows.get(show_id)
        return dict(s) if s else None

    def create_show(self, data):
        if data["movie_id"] not in self.movies:
            raise NotFoundError("Movie not found.")
        sid = data.get("show_id") or f"shw-{len(self.shows)+1}"
        total = int(data["rows"]) * int(data["cols"])
        item = {
            "show_id": sid,
            "movie_id": data["movie_id"],
            "movie_title": self.movies[data["movie_id"]]["title"],
            "city": data["city"],
            "theater": data["theater"],
            "screen": data["screen"],
            "show_datetime": data["show_datetime"],
            "price": float(data["price"]),
            "rows": int(data["rows"]),
            "cols": int(data["cols"]),
            "total_seats": total,
            "available_seats": total,
        }
        self.shows[sid] = item
        return dict(item)

    def update_show(self, show_id, data):
        if show_id not in self.shows:
            raise NotFoundError("Show not found.")
        item = self.create_show(dict(data, show_id=show_id))
        return item

    def delete_show(self, show_id):
        if show_id not in self.shows:
            raise NotFoundError("Show not found.")
        del self.shows[show_id]
        for key in [k for k in self.seats if k[0] == show_id]:
            del self.seats[key]

    def get_booked_seats(self, show_id):
        return sorted(seat_id for (sid, seat_id) in self.seats if sid == show_id)

    def create_booking_atomic(self, show_id, user_email, user_name, seat_ids):
        show = self.shows.get(show_id)
        if not show:
            raise NotFoundError("Show not found.")
        conflicts = [s for s in seat_ids if (show_id, s) in self.seats]
        if conflicts:
            raise SeatAlreadyBookedError(f"Seat(s) already booked: {', '.join(conflicts)}.", seats=conflicts)
        bid = f"MM-{len(self.bookings)+1:04d}"
        for s in seat_ids:
            self.seats[(show_id, s)] = bid
        show["available_seats"] -= len(seat_ids)
        booking = {
            "booking_id": bid,
            "user_email": user_email,
            "user_name": user_name,
            "show_id": show_id,
            "movie_id": show["movie_id"],
            "movie_title": show["movie_title"],
            "city": show["city"],
            "theater": show["theater"],
            "screen": show["screen"],
            "show_datetime": show["show_datetime"],
            "seats": sorted(seat_ids),
            "seat_count": len(seat_ids),
            "price_per_seat": show["price"],
            "total_amount": round(show["price"] * len(seat_ids), 2),
            "status": "CONFIRMED",
            "created_at": "2026-12-22T12:00:00+00:00",
        }
        self.bookings[bid] = booking
        return dict(booking)

    def get_booking(self, booking_id):
        b = self.bookings.get(booking_id)
        return dict(b) if b else None

    def list_bookings_for_user(self, user_email):
        return [dict(b) for b in self.bookings.values() if b["user_email"] == user_email]

    def cancel_booking_atomic(self, booking_id, user_email):
        booking = self.bookings.get(booking_id)
        if not booking or booking["user_email"] != user_email:
            raise NotFoundError("Booking not found.")
        if booking["status"] != "CONFIRMED":
            raise BookingStateError("Already cancelled.")
        booking["status"] = "CANCELLED"
        booking["cancelled_at"] = "2026-12-22T13:00:00+00:00"
        show = self.shows.get(booking["show_id"])
        if show:
            show["available_seats"] += len(booking["seats"])
        for seat_id in booking["seats"]:
            self.seats.pop((booking["show_id"], seat_id), None)
        return dict(booking)

    def get_admin_stats(self):
        confirmed = [b for b in self.bookings.values() if b["status"] == "CONFIRMED"]
        return {
            "total_movies": len(self.movies),
            "total_shows": len(self.shows),
            "confirmed_bookings": len(confirmed),
            "tickets_sold": sum(b["seat_count"] for b in confirmed),
            "revenue": round(sum(b["total_amount"] for b in confirmed), 2),
        }


class FakeNotifier:
    def __init__(self):
        self.subscribed = []
        self.sent = []
        self.cancelled = []

    def subscribe_user(self, email):
        self.subscribed.append(email)
        return {"status": "pending", "subscription_arn": "pending", "message": "Confirmation sent."}

    def get_subscription_status(self, email):
        return {"status": "confirmed", "subscription_arn": "arn:aws:sns:us-east-1:123:topic:sub", "message": "Active."}

    def send_booking_confirmation(self, booking):
        self.sent.append(booking)
        return {"sent": True, "status": "sent", "message": "Email sent."}

    def send_booking_cancellation(self, booking):
        self.cancelled.append(booking)
        return {"sent": True, "status": "sent", "message": "Cancellation sent."}


class MovieMagicAppTests(unittest.TestCase):
    def setUp(self):
        self.repo = InMemoryRepo()
        self.notifier = FakeNotifier()
        self.app = create_app(
            db=self.repo,
            notifier=self.notifier,
            test_config={"TESTING": True, "WTF_CSRF_DISABLED": True, "SECRET_KEY": "test-secret"},
        )
        self.client = self.app.test_client()

        self.movie = self.repo.create_movie(
            {
                "movie_id": "mov-1",
                "title": "Stellar Horizon",
                "genre": "Sci-Fi, Adventure",
                "language": "English",
                "duration_mins": 140,
                "certificate": "PG-13",
                "rating": "8.7",
                "description": "Deep space voyage.",
                "poster_url": "",
                "release_date": "2026-11-14",
                "cities": ["New York"],
            }
        )
        self.show = self.repo.create_show(
            {
                "show_id": "shw-1",
                "movie_id": "mov-1",
                "city": "New York",
                "theater": "CineVerse",
                "screen": "IMAX 1",
                "show_datetime": "2026-12-25T19:00",
                "price": Decimal("15.00"),
                "rows": 5,
                "cols": 8,
            }
        )
        self.repo.create_user(
            email="admin@example.com",
            name="Admin",
            password_hash=generate_password_hash("AdminPass123!", method="pbkdf2:sha256:600000"),
            role="admin",
        )

    def _login(self, email, password):
        return self.client.post("/login", data={"email": email, "password": password}, follow_redirects=False)

    def test_health_endpoint(self):
        resp = self.client.get("/health")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.get_json()["status"], "ok")

    def test_search_movies_by_city_and_genre(self):
        resp = self.client.get("/api/movies?city=New%20York&genre=Sci-Fi")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(len(resp.get_json()["movies"]), 1)

        resp_empty = self.client.get("/api/movies?city=Boston")
        self.assertEqual(len(resp_empty.get_json()["movies"]), 0)

    def test_register_book_prevent_double_booking_and_cancel(self):
        # Register subscribes user to SNS
        resp = self.client.post(
            "/register",
            data={
                "name": "Alice",
                "email": "alice@example.com",
                "password": "StrongPassword1!",
                "confirm_password": "StrongPassword1!",
            },
            follow_redirects=False,
        )
        self.assertEqual(resp.status_code, 302)
        self.assertIn("alice@example.com", self.notifier.subscribed)

        # Book seats A1, A2
        book_resp = self.client.post("/api/bookings", json={"show_id": "shw-1", "seats": ["A1", "A2"]})
        self.assertEqual(book_resp.status_code, 201)
        booking_id = book_resp.get_json()["booking"]["booking_id"]
        self.assertEqual(len(self.notifier.sent), 1)

        # Attempt to book A1 again -> 409 conflict
        dup_resp = self.client.post("/api/bookings", json={"show_id": "shw-1", "seats": ["A1", "A3"]})
        self.assertEqual(dup_resp.status_code, 409)
        self.assertIn("A1", dup_resp.get_json()["conflict_seats"])

        # Cancel booking releases seats
        cancel_resp = self.client.post(f"/api/bookings/{booking_id}/cancel")
        self.assertEqual(cancel_resp.status_code, 200)
        self.assertEqual(self.repo.get_booked_seats("shw-1"), [])

        # Re-booking A1 now succeeds
        rebook_resp = self.client.post("/api/bookings", json={"show_id": "shw-1", "seats": ["A1"]})
        self.assertEqual(rebook_resp.status_code, 201)

    def test_seat_validation_rejects_out_of_range(self):
        self.client.post(
            "/register",
            data={
                "name": "Bob",
                "email": "bob@example.com",
                "password": "StrongPassword1!",
                "confirm_password": "StrongPassword1!",
            },
        )
        resp = self.client.post("/api/bookings", json={"show_id": "shw-1", "seats": ["Z9"]})
        self.assertEqual(resp.status_code, 400)

    def test_admin_crud_requires_admin_role(self):
        # Regular user gets 403
        self.client.post(
            "/register",
            data={
                "name": "User",
                "email": "user@example.com",
                "password": "StrongPassword1!",
                "confirm_password": "StrongPassword1!",
            },
        )
        forbidden = self.client.post("/api/admin/movies", json={"title": "Test"})
        self.assertEqual(forbidden.status_code, 403)
        self.client.post("/logout")

        # Admin can create, update, and delete movie and show
        self._login("admin@example.com", "AdminPass123!")
        create_movie = self.client.post(
            "/api/admin/movies",
            json={
                "title": "New Film",
                "genre": "Drama",
                "language": "English",
                "duration_mins": 110,
                "certificate": "PG",
                "rating": "8.0",
                "description": "A compelling drama.",
                "cities": ["Austin"],
            },
        )
        self.assertEqual(create_movie.status_code, 201)
        new_movie_id = create_movie.get_json()["movie"]["movie_id"]

        update_movie = self.client.put(
            f"/api/admin/movies/{new_movie_id}",
            json={
                "title": "Updated Film",
                "genre": "Drama",
                "language": "English",
                "duration_mins": 115,
                "certificate": "PG-13",
                "rating": "8.3",
                "description": "Updated description.",
                "cities": ["Austin", "Seattle"],
            },
        )
        self.assertEqual(update_movie.status_code, 200)
        self.assertEqual(update_movie.get_json()["movie"]["title"], "Updated Film")

        create_show = self.client.post(
            "/api/admin/shows",
            json={
                "movie_id": new_movie_id,
                "city": "Austin",
                "theater": "Starlight",
                "screen": "Screen 1",
                "show_datetime": "2026-12-26T18:30",
                "price": "14.50",
                "rows": 4,
                "cols": 6,
            },
        )
        self.assertEqual(create_show.status_code, 201)
        new_show_id = create_show.get_json()["show"]["show_id"]

        self.assertEqual(self.client.delete(f"/api/admin/shows/{new_show_id}").status_code, 200)
        self.assertEqual(self.client.delete(f"/api/admin/movies/{new_movie_id}").status_code, 200)


class DynamoDBTransactionUnitTests(unittest.TestCase):
    @patch("db.boto3.client")
    @patch("db.boto3.resource")
    def test_uses_standalone_dynamodb_client_not_resource_meta_client(self, mock_resource_fn, mock_client_fn):
        mock_resource = MagicMock()
        mock_client = MagicMock()
        mock_resource_fn.return_value = mock_resource
        mock_client_fn.return_value = mock_client

        repo = DynamoDBRepository(region_name="ap-south-1")
        mock_resource_fn.assert_called_once_with("dynamodb", region_name="ap-south-1")
        mock_client_fn.assert_called_once_with("dynamodb", region_name="ap-south-1")
        self.assertIs(repo._client, mock_client)
        self.assertIsNot(repo._client, mock_resource.meta.client)

    def test_transact_write_items_uses_conditional_seat_puts(self):
        mock_resource = MagicMock()
        mock_client = MagicMock()
        repo = DynamoDBRepository(
            region_name="us-east-1",
            dynamodb_resource=mock_resource,
            dynamodb_client=mock_client,
        )
        repo.get_show = MagicMock(
            return_value={
                "show_id": "shw-1",
                "movie_id": "mov-1",
                "movie_title": "Stellar Horizon",
                "city": "New York",
                "theater": "CineVerse",
                "screen": "IMAX 1",
                "show_datetime": "2026-12-25T19:00",
                "price": 15.0,
            }
        )

        booking = repo.create_booking_atomic("shw-1", "alice@example.com", "Alice", ["A1", "A2"])
        self.assertEqual(booking["status"], "CONFIRMED")
        mock_client.transact_write_items.assert_called_once()
        tx_items = mock_client.transact_write_items.call_args.kwargs["TransactItems"]
        self.assertEqual(len(tx_items), 4)
        self.assertIn("attribute_not_exists(seat_id)", tx_items[2]["Put"]["ConditionExpression"])
        self.assertIn("available_seats >= :count", tx_items[1]["Update"]["ConditionExpression"])

    def test_transaction_conflict_raises_seat_already_booked(self):
        mock_resource = MagicMock()
        mock_client = MagicMock()
        mock_client.transact_write_items.side_effect = ClientError(
            {
                "Error": {"Code": "TransactionCanceledException", "Message": "Cancelled"},
                "CancellationReasons": [
                    {"Code": "None"},
                    {"Code": "None"},
                    {"Code": "ConditionalCheckFailed"},
                ],
            },
            "TransactWriteItems",
        )
        repo = DynamoDBRepository(
            region_name="us-east-1",
            dynamodb_resource=mock_resource,
            dynamodb_client=mock_client,
        )
        repo.get_show = MagicMock(
            return_value={
                "show_id": "shw-1",
                "movie_id": "mov-1",
                "movie_title": "Stellar Horizon",
                "city": "New York",
                "theater": "CineVerse",
                "screen": "IMAX 1",
                "show_datetime": "2026-12-25T19:00",
                "price": 15.0,
            }
        )
        with self.assertRaises(SeatAlreadyBookedError) as ctx:
            repo.create_booking_atomic("shw-1", "alice@example.com", "Alice", ["A1"])
        self.assertEqual(ctx.exception.seats, ["A1"])


class NotificationServiceUnitTests(unittest.TestCase):
    def test_subscribe_and_publish_with_user_email_filter_policy(self):
        mock_sns = MagicMock()
        paginator = MagicMock()
        paginator.paginate.return_value = [
            {
                "Subscriptions": [
                    {
                        "Protocol": "email",
                        "Endpoint": "alice@example.com",
                        "SubscriptionArn": "arn:aws:sns:us-east-1:123:movie-magic:sub1",
                    }
                ]
            }
        ]
        mock_sns.get_paginator.return_value = paginator
        mock_sns.get_subscription_attributes.return_value = {
            "Attributes": {"FilterPolicy": json.dumps({"user_email": ["alice@example.com"]})}
        }
        mock_sns.publish.return_value = {"MessageId": "msg-1"}

        svc = NotificationService(
            region_name="us-east-1",
            topic_arn="arn:aws:sns:us-east-1:123:movie-magic",
            sns_client=mock_sns,
        )
        result = svc.send_booking_confirmation(
            {
                "booking_id": "MM-1234",
                "user_email": "alice@example.com",
                "user_name": "Alice",
                "movie_title": "Stellar Horizon",
                "city": "New York",
                "theater": "CineVerse",
                "screen": "IMAX 1",
                "show_datetime": "2026-12-25T19:00",
                "seats": ["A1"],
                "seat_count": 1,
                "price_per_seat": 15.0,
                "total_amount": 15.0,
                "status": "CONFIRMED",
            }
        )
        self.assertTrue(result["sent"])
        attrs = mock_sns.publish.call_args.kwargs["MessageAttributes"]
        self.assertEqual(attrs["user_email"]["StringValue"], "alice@example.com")

    def test_subscribe_sets_filter_policy_attribute(self):
        mock_sns = MagicMock()
        paginator = MagicMock()
        paginator.paginate.return_value = [{"Subscriptions": []}]
        mock_sns.get_paginator.return_value = paginator
        mock_sns.subscribe.return_value = {"SubscriptionArn": "pending confirmation"}

        svc = NotificationService(
            region_name="us-east-1",
            topic_arn="arn:aws:sns:us-east-1:123:movie-magic",
            sns_client=mock_sns,
        )
        res = svc.subscribe_user("bob@example.com")
        self.assertEqual(res["status"], "pending")
        call_kwargs = mock_sns.subscribe.call_args.kwargs
        self.assertNotIn("ReturnSubscriptionArn", call_kwargs)
        self.assertEqual(json.loads(call_kwargs["Attributes"]["FilterPolicy"]), {"user_email": ["bob@example.com"]})


if __name__ == "__main__":
    unittest.main()
