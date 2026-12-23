from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal
import logging
import uuid
from typing import Any, Dict, List, Optional, Tuple

import boto3
from boto3.dynamodb.conditions import Attr, Key
from botocore.exceptions import ClientError

from config import Config

logger = logging.getLogger(__name__)


class DatabaseError(Exception):
    """Base database error."""


class DuplicateEntityError(DatabaseError):
    """Raised when an entity already exists."""


class SeatAlreadyBookedError(DatabaseError):
    """Raised when one or more selected seats are already booked."""

    def __init__(self, message: str = "One or more selected seats are already booked.", seats: Optional[List[str]] = None):
        super().__init__(message)
        self.seats = seats or []


class BookingStateError(DatabaseError):
    """Raised when a booking cannot transition to the requested state."""


class NotFoundError(DatabaseError):
    """Raised when a requested record is not found."""


class InsufficientSeatsError(DatabaseError):
    """Raised when a show does not have enough available seats."""


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _to_native(value: Any) -> Any:
    """Recursively convert DynamoDB Decimal values into int/float for JSON/templates."""
    if isinstance(value, list):
        return [_to_native(item) for item in value]
    if isinstance(value, dict):
        return {k: _to_native(v) for k, v in value.items()}
    if isinstance(value, Decimal):
        if value % 1 == 0:
            return int(value)
        return float(value)
    return value


def _to_decimal(value: Any) -> Decimal:
    return Decimal(str(value)).quantize(Decimal("0.01"))


class DynamoDBRepository:
    def __init__(
        self,
        region_name: str = Config.AWS_REGION,
        dynamodb_resource: Any = None,
        dynamodb_client: Any = None,
        users_table_name: str = Config.USERS_TABLE,
        movies_table_name: str = Config.MOVIES_TABLE,
        shows_table_name: str = Config.SHOWS_TABLE,
        bookings_table_name: str = Config.BOOKINGS_TABLE,
        seats_table_name: str = Config.SEATS_TABLE,
    ):
        self.region_name = region_name
        self.users_table_name = users_table_name
        self.movies_table_name = movies_table_name
        self.shows_table_name = shows_table_name
        self.bookings_table_name = bookings_table_name
        self.seats_table_name = seats_table_name

        # No hardcoded credentials: boto3 uses the EC2 IAM role / default credential chain.
        self._resource = dynamodb_resource or boto3.resource("dynamodb", region_name=region_name)
        self._client = dynamodb_client or boto3.client("dynamodb", region_name=region_name)

        self.users = self._resource.Table(users_table_name)
        self.movies = self._resource.Table(movies_table_name)
        self.shows = self._resource.Table(shows_table_name)
        self.bookings = self._resource.Table(bookings_table_name)
        self.seats = self._resource.Table(seats_table_name)

        self._serializer = self._make_serializer()

    @staticmethod
    def _make_serializer():
        from boto3.dynamodb.types import TypeSerializer

        serializer = TypeSerializer()

        def serialize_item(item: Dict[str, Any]) -> Dict[str, Any]:
            return {k: serializer.serialize(v) for k, v in item.items()}

        return serialize_item

    def _scan_all(self, table: Any, **kwargs: Any) -> List[Dict[str, Any]]:
        items: List[Dict[str, Any]] = []
        response = table.scan(**kwargs)
        items.extend(response.get("Items", []))
        while "LastEvaluatedKey" in response:
            response = table.scan(ExclusiveStartKey=response["LastEvaluatedKey"], **kwargs)
            items.extend(response.get("Items", []))
        return items

    def _query_all(self, table: Any, **kwargs: Any) -> List[Dict[str, Any]]:
        items: List[Dict[str, Any]] = []
        response = table.query(**kwargs)
        items.extend(response.get("Items", []))
        while "LastEvaluatedKey" in response:
            response = table.query(ExclusiveStartKey=response["LastEvaluatedKey"], **kwargs)
            items.extend(response.get("Items", []))
        return items

    # ------------------------------------------------------------------
    # Users
    # ------------------------------------------------------------------
    def create_user(
        self,
        email: str,
        name: str,
        password_hash: str,
        role: str = "user",
        sns_subscription_arn: str = "",
    ) -> Dict[str, Any]:
        normalized_email = email.strip().lower()
        item = {
            "email": normalized_email,
            "user_id": str(uuid.uuid4()),
            "name": name.strip(),
            "password_hash": password_hash,
            "role": role,
            "sns_subscription_arn": sns_subscription_arn,
            "created_at": utc_now_iso(),
        }
        try:
            self.users.put_item(
                Item=item,
                ConditionExpression="attribute_not_exists(email)",
            )
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
                raise DuplicateEntityError("An account with this email already exists.") from exc
            logger.exception("Failed to create user %s", normalized_email)
            raise DatabaseError("Unable to create user account.") from exc
        return _to_native(item)

    def get_user(self, email: str) -> Optional[Dict[str, Any]]:
        normalized_email = email.strip().lower()
        try:
            response = self.users.get_item(Key={"email": normalized_email})
        except ClientError as exc:
            logger.exception("Failed to fetch user %s", normalized_email)
            raise DatabaseError("Unable to fetch user account.") from exc
        item = response.get("Item")
        return _to_native(item) if item else None

    def update_user_sns_arn(self, email: str, subscription_arn: str) -> None:
        normalized_email = email.strip().lower()
        try:
            self.users.update_item(
                Key={"email": normalized_email},
                UpdateExpression="SET sns_subscription_arn = :arn",
                ConditionExpression="attribute_exists(email)",
                ExpressionAttributeValues={":arn": subscription_arn},
            )
        except ClientError as exc:
            logger.exception("Failed to update SNS ARN for %s", normalized_email)
            raise DatabaseError("Unable to update notification status.") from exc

    # ------------------------------------------------------------------
    # Movies
    # ------------------------------------------------------------------
    def list_movies(self) -> List[Dict[str, Any]]:
        try:
            items = self._scan_all(self.movies)
        except ClientError as exc:
            logger.exception("Failed to list movies")
            raise DatabaseError("Unable to load movies.") from exc
        movies = [_to_native(item) for item in items]
        movies.sort(key=lambda m: m.get("title", "").lower())
        return movies

    def search_movies(
        self,
        query: Optional[str] = None,
        city: Optional[str] = None,
        genre: Optional[str] = None,
    ) -> Tuple[List[Dict[str, Any]], List[str], List[str]]:
        movies = self.list_movies()
        shows = self.list_shows()

        city_map: Dict[str, set] = {}
        all_cities: set = set()
        for show in shows:
            show_city = (show.get("city") or "").strip()
            if show_city:
                all_cities.add(show_city)
                city_map.setdefault(show["movie_id"], set()).add(show_city)

        all_genres: set = set()
        for movie in movies:
            movie_cities = set(movie.get("cities") or []) | city_map.get(movie["movie_id"], set())
            movie["available_cities"] = sorted(movie_cities)
            all_cities.update(movie_cities)
            for g in (movie.get("genre") or "").split(","):
                cleaned = g.strip()
                if cleaned:
                    all_genres.add(cleaned)

        q_norm = (query or "").strip().lower()
        city_norm = (city or "").strip().lower()
        genre_norm = (genre or "").strip().lower()

        filtered: List[Dict[str, Any]] = []
        for movie in movies:
            if q_norm:
                haystack = " ".join(
                    [
                        movie.get("title", ""),
                        movie.get("description", ""),
                        movie.get("genre", ""),
                        movie.get("language", ""),
                    ]
                ).lower()
                if q_norm not in haystack:
                    continue
            if city_norm:
                movie_cities_lower = {c.lower() for c in movie.get("available_cities", [])}
                if city_norm not in movie_cities_lower:
                    continue
            if genre_norm:
                movie_genres_lower = {
                    g.strip().lower() for g in (movie.get("genre") or "").split(",") if g.strip()
                }
                if genre_norm not in movie_genres_lower:
                    continue
            filtered.append(movie)

        return filtered, sorted(all_cities), sorted(all_genres)

    def get_movie(self, movie_id: str) -> Optional[Dict[str, Any]]:
        try:
            response = self.movies.get_item(Key={"movie_id": movie_id})
        except ClientError as exc:
            logger.exception("Failed to get movie %s", movie_id)
            raise DatabaseError("Unable to load movie details.") from exc
        item = response.get("Item")
        return _to_native(item) if item else None

    def create_movie(self, data: Dict[str, Any]) -> Dict[str, Any]:
        now = utc_now_iso()
        movie_id = data.get("movie_id") or f"mov-{uuid.uuid4().hex[:10]}"
        item = {
            "movie_id": movie_id,
            "title": data["title"],
            "genre": data["genre"],
            "language": data["language"],
            "duration_mins": int(data["duration_mins"]),
            "certificate": data["certificate"],
            "rating": str(data.get("rating", "N/A")),
            "description": data["description"],
            "poster_url": data.get("poster_url", ""),
            "release_date": data.get("release_date", ""),
            "cities": sorted({c.strip() for c in data.get("cities", []) if c.strip()}),
            "created_at": now,
            "updated_at": now,
        }
        try:
            self.movies.put_item(
                Item=item,
                ConditionExpression="attribute_not_exists(movie_id)",
            )
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
                raise DuplicateEntityError("A movie with this ID already exists.") from exc
            logger.exception("Failed to create movie")
            raise DatabaseError("Unable to create movie.") from exc
        return _to_native(item)

    def update_movie(self, movie_id: str, data: Dict[str, Any]) -> Dict[str, Any]:
        now = utc_now_iso()
        cities = sorted({c.strip() for c in data.get("cities", []) if c.strip()})
        try:
            response = self.movies.update_item(
                Key={"movie_id": movie_id},
                UpdateExpression=(
                    "SET title = :title, genre = :genre, #lang = :lang, "
                    "duration_mins = :duration, certificate = :cert, rating = :rating, "
                    "description = :desc, poster_url = :poster, release_date = :rdate, "
                    "cities = :cities, updated_at = :updated"
                ),
                ConditionExpression="attribute_exists(movie_id)",
                ExpressionAttributeNames={"#lang": "language"},
                ExpressionAttributeValues={
                    ":title": data["title"],
                    ":genre": data["genre"],
                    ":lang": data["language"],
                    ":duration": int(data["duration_mins"]),
                    ":cert": data["certificate"],
                    ":rating": str(data.get("rating", "N/A")),
                    ":desc": data["description"],
                    ":poster": data.get("poster_url", ""),
                    ":rdate": data.get("release_date", ""),
                    ":cities": cities,
                    ":updated": now,
                },
                ReturnValues="ALL_NEW",
            )
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
                raise NotFoundError("Movie not found.") from exc
            logger.exception("Failed to update movie %s", movie_id)
            raise DatabaseError("Unable to update movie.") from exc

        updated_movie = _to_native(response["Attributes"])
        # Keep denormalized movie_title in sync across shows
        for show in self.list_shows_for_movie(movie_id):
            if show.get("movie_title") != updated_movie["title"]:
                try:
                    self.shows.update_item(
                        Key={"show_id": show["show_id"]},
                        UpdateExpression="SET movie_title = :t",
                        ExpressionAttributeValues={":t": updated_movie["title"]},
                    )
                except ClientError:
                    logger.warning("Failed to sync movie title for show %s", show["show_id"])
        return updated_movie

    def delete_movie(self, movie_id: str) -> None:
        if not self.get_movie(movie_id):
            raise NotFoundError("Movie not found.")
        shows = self.list_shows_for_movie(movie_id)
        for show in shows:
            self.delete_show(show["show_id"])
        try:
            self.movies.delete_item(
                Key={"movie_id": movie_id},
                ConditionExpression="attribute_exists(movie_id)",
            )
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
                raise NotFoundError("Movie not found.") from exc
            logger.exception("Failed to delete movie %s", movie_id)
            raise DatabaseError("Unable to delete movie.") from exc

    # ------------------------------------------------------------------
    # Shows
    # ------------------------------------------------------------------
    def list_shows(self) -> List[Dict[str, Any]]:
        try:
            items = self._scan_all(self.shows)
        except ClientError as exc:
            logger.exception("Failed to list shows")
            raise DatabaseError("Unable to load shows.") from exc
        shows = [_to_native(item) for item in items]
        shows.sort(key=lambda s: (s.get("show_datetime", ""), s.get("city", ""), s.get("theater", "")))
        return shows

    def list_shows_for_movie(self, movie_id: str, city: Optional[str] = None) -> List[Dict[str, Any]]:
        try:
            items = self._query_all(
                self.shows,
                IndexName="movie_id-index",
                KeyConditionExpression=Key("movie_id").eq(movie_id),
            )
        except ClientError as exc:
            logger.exception("Failed to query shows for movie %s", movie_id)
            raise DatabaseError("Unable to load showtimes.") from exc

        shows = [_to_native(item) for item in items]
        if city:
            city_norm = city.strip().lower()
            shows = [s for s in shows if (s.get("city") or "").strip().lower() == city_norm]
        shows.sort(key=lambda s: (s.get("show_datetime", ""), s.get("city", ""), s.get("theater", "")))
        return shows

    def get_show(self, show_id: str) -> Optional[Dict[str, Any]]:
        try:
            response = self.shows.get_item(Key={"show_id": show_id})
        except ClientError as exc:
            logger.exception("Failed to get show %s", show_id)
            raise DatabaseError("Unable to load show.") from exc
        item = response.get("Item")
        return _to_native(item) if item else None

    def create_show(self, data: Dict[str, Any]) -> Dict[str, Any]:
        movie = self.get_movie(data["movie_id"])
        if not movie:
            raise NotFoundError("Selected movie does not exist.")

        rows = int(data["rows"])
        cols = int(data["cols"])
        total_seats = rows * cols
        show_id = data.get("show_id") or f"shw-{uuid.uuid4().hex[:10]}"
        item = {
            "show_id": show_id,
            "movie_id": movie["movie_id"],
            "movie_title": movie["title"],
            "city": data["city"],
            "theater": data["theater"],
            "screen": data["screen"],
            "show_datetime": data["show_datetime"],
            "price": _to_decimal(data["price"]),
            "rows": rows,
            "cols": cols,
            "total_seats": total_seats,
            "available_seats": total_seats,
            "created_at": utc_now_iso(),
        }
        try:
            self.shows.put_item(
                Item=item,
                ConditionExpression="attribute_not_exists(show_id)",
            )
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
                raise DuplicateEntityError("A show with this ID already exists.") from exc
            logger.exception("Failed to create show")
            raise DatabaseError("Unable to create show.") from exc

        # Ensure movie city list includes this show's city
        movie_cities = set(movie.get("cities") or [])
        if data["city"] not in movie_cities:
            movie_cities.add(data["city"])
            try:
                self.movies.update_item(
                    Key={"movie_id": movie["movie_id"]},
                    UpdateExpression="SET cities = :c, updated_at = :u",
                    ExpressionAttributeValues={":c": sorted(movie_cities), ":u": utc_now_iso()},
                )
            except ClientError:
                logger.warning("Failed to add city %s to movie %s", data["city"], movie["movie_id"])

        return _to_native(item)

    def update_show(self, show_id: str, data: Dict[str, Any]) -> Dict[str, Any]:
        existing = self.get_show(show_id)
        if not existing:
            raise NotFoundError("Show not found.")

        movie = self.get_movie(data["movie_id"])
        if not movie:
            raise NotFoundError("Selected movie does not exist.")

        booked_seats = self.get_booked_seats(show_id)
        rows = int(data["rows"])
        cols = int(data["cols"])

        # Ensure resized layout does not drop already booked seats
        for seat_id in booked_seats:
            row_idx = ord(seat_id[0]) - ord("A")
            col_idx = int(seat_id[1:]) - 1
            if row_idx >= rows or col_idx >= cols:
                raise BookingStateError(
                    f"Cannot shrink seating below already booked seat {seat_id}."
                )

        total_seats = rows * cols
        available_seats = max(0, total_seats - len(booked_seats))
        try:
            response = self.shows.update_item(
                Key={"show_id": show_id},
                UpdateExpression=(
                    "SET movie_id = :mid, movie_title = :mtitle, city = :city, "
                    "theater = :theater, screen = :screen, show_datetime = :dt, "
                    "price = :price, #r = :rows, #c = :cols, total_seats = :total, "
                    "available_seats = :avail"
                ),
                ConditionExpression="attribute_exists(show_id)",
                ExpressionAttributeNames={"#r": "rows", "#c": "cols"},
                ExpressionAttributeValues={
                    ":mid": movie["movie_id"],
                    ":mtitle": movie["title"],
                    ":city": data["city"],
                    ":theater": data["theater"],
                    ":screen": data["screen"],
                    ":dt": data["show_datetime"],
                    ":price": _to_decimal(data["price"]),
                    ":rows": rows,
                    ":cols": cols,
                    ":total": total_seats,
                    ":avail": available_seats,
                },
                ReturnValues="ALL_NEW",
            )
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
                raise NotFoundError("Show not found.") from exc
            logger.exception("Failed to update show %s", show_id)
            raise DatabaseError("Unable to update show.") from exc
        return _to_native(response["Attributes"])

    def delete_show(self, show_id: str) -> None:
        if not self.get_show(show_id):
            raise NotFoundError("Show not found.")
        try:
            seat_items = self._query_all(
                self.seats,
                KeyConditionExpression=Key("show_id").eq(show_id),
            )
            with self.seats.batch_writer() as batch:
                for seat in seat_items:
                    batch.delete_item(Key={"show_id": show_id, "seat_id": seat["seat_id"]})
            self.shows.delete_item(
                Key={"show_id": show_id},
                ConditionExpression="attribute_exists(show_id)",
            )
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
                raise NotFoundError("Show not found.") from exc
            logger.exception("Failed to delete show %s", show_id)
            raise DatabaseError("Unable to delete show.") from exc

    # ------------------------------------------------------------------
    # Seats & Atomic Bookings
    # ------------------------------------------------------------------
    def get_booked_seats(self, show_id: str) -> List[str]:
        try:
            items = self._query_all(
                self.seats,
                KeyConditionExpression=Key("show_id").eq(show_id),
            )
        except ClientError as exc:
            logger.exception("Failed to load booked seats for show %s", show_id)
            raise DatabaseError("Unable to load seat availability.") from exc
        return sorted(item["seat_id"] for item in items)

    def create_booking_atomic(
        self,
        show_id: str,
        user_email: str,
        user_name: str,
        seat_ids: List[str],
    ) -> Dict[str, Any]:
        """Atomically lock seats, decrement availability, and persist booking using DynamoDB TransactWriteItems."""
        show = self.get_show(show_id)
        if not show:
            raise NotFoundError("Show not found.")

        unique_seats = sorted(set(seat_ids))
        seat_count = len(unique_seats)
        price_per_seat = _to_decimal(show["price"])
        total_amount = (price_per_seat * seat_count).quantize(Decimal("0.01"))
        booking_id = f"MM-{uuid.uuid4().hex[:8].upper()}"
        now = utc_now_iso()
        normalized_email = user_email.strip().lower()

        booking_item: Dict[str, Any] = {
            "booking_id": booking_id,
            "user_email": normalized_email,
            "user_name": user_name,
            "show_id": show["show_id"],
            "movie_id": show["movie_id"],
            "movie_title": show["movie_title"],
            "city": show["city"],
            "theater": show["theater"],
            "screen": show["screen"],
            "show_datetime": show["show_datetime"],
            "seats": unique_seats,
            "seat_count": seat_count,
            "price_per_seat": price_per_seat,
            "total_amount": total_amount,
            "status": "CONFIRMED",
            "created_at": now,
        }

        transact_items: List[Dict[str, Any]] = [
            {
                "Put": {
                    "TableName": self.bookings_table_name,
                    "Item": self._serializer(booking_item),
                    "ConditionExpression": "attribute_not_exists(booking_id)",
                }
            },
            {
                "Update": {
                    "TableName": self.shows_table_name,
                    "Key": self._serializer({"show_id": show_id}),
                    "UpdateExpression": "SET available_seats = available_seats - :count",
                    "ConditionExpression": "attribute_exists(show_id) AND available_seats >= :count",
                    "ExpressionAttributeValues": self._serializer({":count": seat_count}),
                }
            },
        ]

        # Conditional Put per seat ensures a seat can never be booked twice.
        for seat_id in unique_seats:
            seat_lock = {
                "show_id": show_id,
                "seat_id": seat_id,
                "booking_id": booking_id,
                "user_email": normalized_email,
                "booked_at": now,
            }
            transact_items.append(
                {
                    "Put": {
                        "TableName": self.seats_table_name,
                        "Item": self._serializer(seat_lock),
                        "ConditionExpression": "attribute_not_exists(show_id) AND attribute_not_exists(seat_id)",
                    }
                }
            )

        try:
            self._client.transact_write_items(TransactItems=transact_items)
        except ClientError as exc:
            error_code = exc.response.get("Error", {}).get("Code", "")
            if error_code == "TransactionCanceledException":
                reasons = exc.response.get("CancellationReasons") or []
                seat_conflicts: List[str] = []
                for idx, seat_id in enumerate(unique_seats):
                    reason_idx = idx + 2
                    if reason_idx < len(reasons) and reasons[reason_idx].get("Code") == "ConditionalCheckFailed":
                        seat_conflicts.append(seat_id)
                if seat_conflicts:
                    raise SeatAlreadyBookedError(
                        f"Seat(s) already booked: {', '.join(seat_conflicts)}. Please choose different seats.",
                        seats=seat_conflicts,
                    ) from exc
                if len(reasons) > 1 and reasons[1].get("Code") == "ConditionalCheckFailed":
                    raise InsufficientSeatsError("Not enough seats available for this show.") from exc
                raise SeatAlreadyBookedError(
                    "Selected seats could not be booked because availability changed. Please try again."
                ) from exc
            logger.exception("Transaction failed while booking seats for show %s", show_id)
            raise DatabaseError("Unable to complete booking right now. Please try again.") from exc

        return _to_native(booking_item)

    def get_booking(self, booking_id: str) -> Optional[Dict[str, Any]]:
        try:
            response = self.bookings.get_item(Key={"booking_id": booking_id})
        except ClientError as exc:
            logger.exception("Failed to fetch booking %s", booking_id)
            raise DatabaseError("Unable to load booking.") from exc
        item = response.get("Item")
        return _to_native(item) if item else None

    def list_bookings_for_user(self, user_email: str) -> List[Dict[str, Any]]:
        normalized_email = user_email.strip().lower()
        try:
            items = self._query_all(
                self.bookings,
                IndexName="user_email-index",
                KeyConditionExpression=Key("user_email").eq(normalized_email),
                ScanIndexForward=False,
            )
        except ClientError as exc:
            logger.exception("Failed to list bookings for user %s", normalized_email)
            raise DatabaseError("Unable to load your bookings.") from exc
        return [_to_native(item) for item in items]

    def cancel_booking_atomic(self, booking_id: str, user_email: str) -> Dict[str, Any]:
        """Atomically cancel a confirmed booking, release its seat locks, and restore show availability."""
        normalized_email = user_email.strip().lower()
        booking = self.get_booking(booking_id)
        if not booking or booking.get("user_email") != normalized_email:
            raise NotFoundError("Booking not found.")
        if booking.get("status") != "CONFIRMED":
            raise BookingStateError("This booking has already been cancelled.")

        seats = list(booking.get("seats") or [])
        seat_count = len(seats)
        show_id = booking["show_id"]
        now = utc_now_iso()

        transact_items: List[Dict[str, Any]] = [
            {
                "Update": {
                    "TableName": self.bookings_table_name,
                    "Key": self._serializer({"booking_id": booking_id}),
                    "UpdateExpression": "SET #status = :cancelled, cancelled_at = :now",
                    "ConditionExpression": (
                        "attribute_exists(booking_id) AND user_email = :email AND #status = :confirmed"
                    ),
                    "ExpressionAttributeNames": {"#status": "status"},
                    "ExpressionAttributeValues": self._serializer(
                        {
                            ":cancelled": "CANCELLED",
                            ":confirmed": "CONFIRMED",
                            ":email": normalized_email,
                            ":now": now,
                        }
                    ),
                }
            }
        ]

        # Only restore show seats if the show still exists
        if self.get_show(show_id):
            transact_items.append(
                {
                    "Update": {
                        "TableName": self.shows_table_name,
                        "Key": self._serializer({"show_id": show_id}),
                        "UpdateExpression": "SET available_seats = available_seats + :count",
                        "ConditionExpression": "attribute_exists(show_id)",
                        "ExpressionAttributeValues": self._serializer({":count": seat_count}),
                    }
                }
            )

        for seat_id in seats:
            transact_items.append(
                {
                    "Delete": {
                        "TableName": self.seats_table_name,
                        "Key": self._serializer({"show_id": show_id, "seat_id": seat_id}),
                        "ConditionExpression": "booking_id = :bid",
                        "ExpressionAttributeValues": self._serializer({":bid": booking_id}),
                    }
                }
            )

        try:
            self._client.transact_write_items(TransactItems=transact_items)
        except ClientError as exc:
            error_code = exc.response.get("Error", {}).get("Code", "")
            if error_code == "TransactionCanceledException":
                raise BookingStateError("This booking could not be cancelled or was already cancelled.") from exc
            logger.exception("Transaction failed while cancelling booking %s", booking_id)
            raise DatabaseError("Unable to cancel booking right now.") from exc

        booking["status"] = "CANCELLED"
        booking["cancelled_at"] = now
        return _to_native(booking)

    # ------------------------------------------------------------------
    # Admin Analytics Summary
    # ------------------------------------------------------------------
    def get_admin_stats(self) -> Dict[str, Any]:
        movies = self.list_movies()
        shows = self.list_shows()
        try:
            all_bookings = self._scan_all(
                self.bookings,
                FilterExpression=Attr("status").eq("CONFIRMED"),
            )
        except ClientError:
            all_bookings = []
        revenue = sum(float(b.get("total_amount", 0)) for b in all_bookings)
        tickets = sum(int(b.get("seat_count", 0)) for b in all_bookings)
        return {
            "total_movies": len(movies),
            "total_shows": len(shows),
            "confirmed_bookings": len(all_bookings),
            "tickets_sold": tickets,
            "revenue": round(revenue, 2),
        }
