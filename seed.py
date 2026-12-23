from __future__ import annotations

from datetime import datetime, timedelta
from decimal import Decimal
import logging
import os
import sys

from werkzeug.security import generate_password_hash

from config import Config
from db import DuplicateEntityError, DynamoDBRepository

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s: %(message)s")
logger = logging.getLogger(__name__)


SAMPLE_MOVIES = [
    {
        "movie_id": "mov-stellar-horizon",
        "title": "Stellar Horizon",
        "genre": "Sci-Fi, Adventure",
        "language": "English",
        "duration_mins": 148,
        "certificate": "PG-13",
        "rating": "8.7",
        "release_date": "2026-11-14",
        "description": "A crew of deep-space cartographers uncovers a repeating signal beyond the Kuiper Belt and races against time to decode its origin.",
        "poster_url": "https://images.unsplash.com/photo-1534447677768-be436bb09401?auto=format&fit=crop&w=600&q=80",
        "cities": ["New York", "Austin", "Seattle"],
    },
    {
        "movie_id": "mov-midnight-expressway",
        "title": "Midnight Expressway",
        "genre": "Action, Thriller",
        "language": "English",
        "duration_mins": 124,
        "certificate": "R",
        "rating": "8.2",
        "release_date": "2026-12-01",
        "description": "When an encrypted courier drive goes missing on the interstate, an ex-stunt driver has until sunrise to clear her name across three cities.",
        "poster_url": "https://images.unsplash.com/photo-1519501025264-65ba15a82390?auto=format&fit=crop&w=600&q=80",
        "cities": ["New York", "Chicago", "Austin"],
    },
    {
        "movie_id": "mov-autumn-in-kyoto",
        "title": "Autumn in Kyoto",
        "genre": "Drama, Romance",
        "language": "Japanese",
        "duration_mins": 116,
        "certificate": "PG",
        "rating": "8.4",
        "release_date": "2026-10-22",
        "description": "Two strangers restoring a century-old tea house cross paths over four seasons and rediscover what it means to start over.",
        "poster_url": "https://images.unsplash.com/photo-1493976040374-85c8e12f0c0e?auto=format&fit=crop&w=600&q=80",
        "cities": ["Seattle", "San Francisco", "New York"],
    },
    {
        "movie_id": "mov-laugh-track",
        "title": "The Last Laugh Track",
        "genre": "Comedy, Drama",
        "language": "English",
        "duration_mins": 108,
        "certificate": "PG-13",
        "rating": "7.9",
        "release_date": "2026-11-28",
        "description": "A washed-up sitcom writer teams up with an ambitious open-mic comic to save a neighborhood theater with one unforgettable live broadcast.",
        "poster_url": "https://images.unsplash.com/photo-1517604931442-7e0c8ed2963c?auto=format&fit=crop&w=600&q=80",
        "cities": ["Chicago", "Austin", "San Francisco"],
    },
    {
        "movie_id": "mov-echoes-beneath",
        "title": "Echoes Beneath",
        "genre": "Mystery, Thriller",
        "language": "English",
        "duration_mins": 131,
        "certificate": "PG-13",
        "rating": "8.1",
        "release_date": "2026-12-10",
        "description": "An acoustic engineer surveying a decommissioned subway tunnel records footsteps where no one has walked in forty years.",
        "poster_url": "https://images.unsplash.com/photo-1478720568477-152d9b164e26?auto=format&fit=crop&w=600&q=80",
        "cities": ["New York", "Chicago", "Seattle"],
    },
    {
        "movie_id": "mov-paper-wings",
        "title": "Paper Wings",
        "genre": "Animation, Adventure",
        "language": "English",
        "duration_mins": 102,
        "certificate": "G",
        "rating": "8.6",
        "release_date": "2026-12-05",
        "description": "A young inventor folds a glider that rides the wind currents above the clouds, leading her and a mischievous sparrow toward a forgotten sky city.",
        "poster_url": "https://images.unsplash.com/photo-1489599849927-2ee91cede3ba?auto=format&fit=crop&w=600&q=80",
        "cities": ["Austin", "Seattle", "San Francisco", "Chicago"],
    },
]


def _build_shows():
    base = datetime.now().replace(minute=0, second=0, microsecond=0) + timedelta(days=1)
    return [
        ("shw-sh-nyc-1", "mov-stellar-horizon", "New York", "CineVerse Midtown", "IMAX Screen 1", base.replace(hour=14, minute=30), "18.50", 6, 10),
        ("shw-sh-nyc-2", "mov-stellar-horizon", "New York", "CineVerse Midtown", "Dolby Screen 3", base.replace(hour=19, minute=15), "21.00", 6, 10),
        ("shw-sh-aus-1", "mov-stellar-horizon", "Austin", "Starlight Congress", "Screen 2", (base + timedelta(days=1)).replace(hour=17, minute=0), "15.00", 6, 8),
        ("shw-sh-sea-1", "mov-stellar-horizon", "Seattle", "Cascade Cinema", "Laser 1", (base + timedelta(days=1)).replace(hour=20, minute=30), "16.50", 6, 10),

        ("shw-me-nyc-1", "mov-midnight-expressway", "New York", "Hudson Grand", "Screen 4", base.replace(hour=21, minute=0), "17.00", 6, 10),
        ("shw-me-chi-1", "mov-midnight-expressway", "Chicago", "Lakeview Multiplex", "Screen 1", (base + timedelta(days=1)).replace(hour=18, minute=45), "14.50", 6, 10),
        ("shw-me-aus-1", "mov-midnight-expressway", "Austin", "Starlight Congress", "Screen 5", (base + timedelta(days=2)).replace(hour=21, minute=15), "14.00", 5, 8),

        ("shw-ak-sea-1", "mov-autumn-in-kyoto", "Seattle", "Cascade Cinema", "Art House 2", base.replace(hour=16, minute=0), "13.50", 5, 8),
        ("shw-ak-sfo-1", "mov-autumn-in-kyoto", "San Francisco", "Bayfront Pavilion", "Screen 3", (base + timedelta(days=1)).replace(hour=15, minute=30), "16.00", 5, 8),
        ("shw-ak-nyc-1", "mov-autumn-in-kyoto", "New York", "Village Lumiere", "Screen 1", (base + timedelta(days=2)).replace(hour=18, minute=0), "16.50", 5, 8),

        ("shw-lt-chi-1", "mov-laugh-track", "Chicago", "Lakeview Multiplex", "Screen 3", base.replace(hour=18, minute=0), "13.00", 6, 8),
        ("shw-lt-aus-1", "mov-laugh-track", "Austin", "Alamo Ridge", "Screen 2", (base + timedelta(days=1)).replace(hour=19, minute=30), "12.50", 6, 8),
        ("shw-lt-sfo-1", "mov-laugh-track", "San Francisco", "Bayfront Pavilion", "Screen 1", (base + timedelta(days=2)).replace(hour=20, minute=0), "15.00", 6, 8),

        ("shw-eb-nyc-1", "mov-echoes-beneath", "New York", "Hudson Grand", "Screen 2", (base + timedelta(days=1)).replace(hour=21, minute=30), "17.50", 6, 10),
        ("shw-eb-chi-1", "mov-echoes-beneath", "Chicago", "Loop Cinema", "Screen 4", (base + timedelta(days=2)).replace(hour=20, minute=15), "14.50", 6, 10),
        ("shw-eb-sea-1", "mov-echoes-beneath", "Seattle", "Cascade Cinema", "Laser 2", (base + timedelta(days=2)).replace(hour=19, minute=0), "15.50", 6, 8),

        ("shw-pw-aus-1", "mov-paper-wings", "Austin", "Alamo Ridge", "Family 1", base.replace(hour=11, minute=30), "11.00", 6, 10),
        ("shw-pw-sea-1", "mov-paper-wings", "Seattle", "Cascade Cinema", "Screen 3", (base + timedelta(days=1)).replace(hour=13, minute=0), "12.00", 6, 10),
        ("shw-pw-sfo-1", "mov-paper-wings", "San Francisco", "Bayfront Pavilion", "Screen 2", (base + timedelta(days=1)).replace(hour=11, minute=0), "13.50", 6, 10),
        ("shw-pw-chi-1", "mov-paper-wings", "Chicago", "Loop Cinema", "Screen 1", (base + timedelta(days=2)).replace(hour=14, minute=0), "12.00", 6, 10),
    ]


def seed_admin(repo: DynamoDBRepository) -> None:
    admin_password = os.getenv("ADMIN_PASSWORD", "").strip()
    if not admin_password:
        logger.warning("ADMIN_PASSWORD not set; skipping admin user creation.")
        return
    if repo.get_user(Config.ADMIN_EMAIL):
        logger.info("Admin user already exists: %s", Config.ADMIN_EMAIL)
        return
    repo.create_user(
        email=Config.ADMIN_EMAIL,
        name=Config.ADMIN_NAME,
        password_hash=generate_password_hash(admin_password, method="pbkdf2:sha256:600000"),
        role="admin",
    )
    logger.info("Created admin user: %s", Config.ADMIN_EMAIL)


def seed_movies_and_shows(repo: DynamoDBRepository) -> None:
    for movie in SAMPLE_MOVIES:
        try:
            repo.create_movie(movie)
            logger.info("Seeded movie: %s", movie["title"])
        except DuplicateEntityError:
            logger.info("Movie already exists: %s", movie["title"])

    for show_id, movie_id, city, theater, screen, dt, price, rows, cols in _build_shows():
        try:
            repo.create_show(
                {
                    "show_id": show_id,
                    "movie_id": movie_id,
                    "city": city,
                    "theater": theater,
                    "screen": screen,
                    "show_datetime": dt.strftime("%Y-%m-%dT%H:%M"),
                    "price": Decimal(price),
                    "rows": rows,
                    "cols": cols,
                }
            )
            logger.info("Seeded show: %s (%s - %s)", show_id, city, theater)
        except DuplicateEntityError:
            logger.info("Show already exists: %s", show_id)


def main() -> int:
    repo = DynamoDBRepository(region_name=Config.AWS_REGION)
    seed_admin(repo)
    seed_movies_and_shows(repo)
    logger.info("Seeding complete.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
