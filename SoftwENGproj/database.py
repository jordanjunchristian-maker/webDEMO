"""MySQL-backed account storage for ExamGuard."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets

import mysql.connector
from mysql.connector.errors import IntegrityError


PASSWORD_HASH_ITERATIONS = 600_000
PASSWORD_HASH_PREFIX = "pbkdf2_sha256"


def database_config() -> dict[str, str | int]:
    """Read MySQL settings, defaulting to the verified local XAMPP setup."""
    try:
        port = int(os.environ.get("EXAMGUARD_DB_PORT", "3306"))
    except ValueError as error:
        raise RuntimeError("EXAMGUARD_DB_PORT must be a valid port number.") from error
    if not 1 <= port <= 65535:
        raise RuntimeError("EXAMGUARD_DB_PORT must be between 1 and 65535.")

    return {
        "host": os.environ.get("EXAMGUARD_DB_HOST", "127.0.0.1"),
        "port": port,
        "database": os.environ.get("EXAMGUARD_DB_NAME", "newsirdom"),
        "user": os.environ.get("EXAMGUARD_DB_USER", "root").strip(),
        "password": os.environ.get("EXAMGUARD_DB_PASSWORD", ""),
    }


def check_database() -> None:
    """Check database connectivity and required account table columns."""
    connection = mysql.connector.connect(**database_config(), connection_timeout=5)
    try:
        cursor = connection.cursor()
        try:
            cursor.execute("SELECT userid, player, password FROM exgrd LIMIT 0")
            cursor.fetchall()
        finally:
            cursor.close()
    finally:
        connection.close()


def hash_password(password: str) -> str:
    """Hash a password with a random salt using PBKDF2-HMAC-SHA256."""
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac(
        "sha256",
        password.encode("utf-8"),
        salt,
        PASSWORD_HASH_ITERATIONS,
    )
    salt_text = base64.urlsafe_b64encode(salt).decode("ascii").rstrip("=")
    digest_text = base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")
    return (
        f"{PASSWORD_HASH_PREFIX}${PASSWORD_HASH_ITERATIONS}"
        f"${salt_text}${digest_text}"
    )


def verify_password(password: str, stored_hash: str) -> bool:
    """Check a password against a PBKDF2 hash; never accept plain-text values."""
    try:
        algorithm, rounds_text, salt_text, digest_text = stored_hash.split("$")
        if algorithm != PASSWORD_HASH_PREFIX:
            return False
        rounds = int(rounds_text)
        if not 1 <= rounds <= 10_000_000:
            return False
        salt = base64.urlsafe_b64decode(salt_text + "=" * (-len(salt_text) % 4))
        expected = base64.urlsafe_b64decode(
            digest_text + "=" * (-len(digest_text) % 4)
        )
    except (ValueError, TypeError):
        return False

    actual = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, rounds)
    return hmac.compare_digest(actual, expected)


def normalize_username(username: str) -> str:
    """Normalize usernames to reject obvious duplicates regardless of case or spacing."""
    normalized = username.strip()
    if not normalized:
        raise ValueError("Username cannot be empty.")
    return normalized.casefold()


def register_user(username: str, password: str) -> bool:
    """Create an account; return False when that username already exists."""
    trimmed_username = username.strip()
    if not trimmed_username:
        return False

    connection = mysql.connector.connect(**database_config())
    try:
        cursor = connection.cursor()
        try:
            cursor.execute(
                "SELECT 1 FROM exgrd WHERE player = %s LIMIT 1",
                (trimmed_username,),
            )
            if cursor.fetchone() is not None:
                return False

            cursor.execute(
                "INSERT INTO exgrd (player, password) VALUES (%s, %s)",
                (trimmed_username, hash_password(password)),
            )
            connection.commit()
            return True
        except IntegrityError:
            connection.rollback()
            return False
        finally:
            cursor.close()
    finally:
        connection.close()


def authenticate_user(username: str, password: str) -> bool:
    """Return whether the supplied credentials match an account."""
    trimmed_username = username.strip()
    if not trimmed_username:
        return False

    connection = mysql.connector.connect(**database_config())
    try:
        cursor = connection.cursor()
        try:
            cursor.execute(
                "SELECT password FROM exgrd WHERE player = %s LIMIT 1",
                (trimmed_username,),
            )
            row = cursor.fetchone()
            return row is not None and verify_password(password, row[0])
        finally:
            cursor.close()
    finally:
        connection.close()


def save_quiz(
    username: str,
    quiz_type: str,
    quiz_data: list[dict[str, object]],
) -> None:
    """Save a quiz in the dedicated local quiz database."""
    config = database_config()
    config["database"] = "sirdomq"
    connection = mysql.connector.connect(**config)
    try:
        cursor = connection.cursor()
        try:
            cursor.execute(
                "INSERT INTO quizzesq (username, Quiz_type, Quiz_data) "
                "VALUES (%s, %s, %s)",
                (username, quiz_type, json.dumps(quiz_data, ensure_ascii=False)),
            )
            connection.commit()
        finally:
            cursor.close()
    finally:
        connection.close()


def count_quizzes(username: str) -> int:
    """Return the number of quizzes saved by a user in the quiz database."""
    config = database_config()
    config["database"] = "sirdomq"
    connection = mysql.connector.connect(**config)
    try:
        cursor = connection.cursor()
        try:
            cursor.execute(
                "SELECT COUNT(*) FROM quizzesq WHERE username = %s",
                (username,),
            )
            row = cursor.fetchone()
            if row is None:
                raise RuntimeError("The quiz count query returned no result.")
            return int(row[0])
        finally:
            cursor.close()
    finally:
        connection.close()


def get_saved_quizzes(username: str) -> list[dict[str, object]]:
    """Return a user's saved quizzes, with their JSON question data decoded."""
    config = database_config()
    config["database"] = "sirdomq"
    connection = mysql.connector.connect(**config)
    try:
        cursor = connection.cursor()
        try:
            cursor.execute(
                "SELECT quiz_ID, Quiz_type, Quiz_data FROM quizzesq "
                "WHERE username = %s ORDER BY quiz_ID",
                (username,),
            )
            rows = cursor.fetchall()
            quizzes: list[dict[str, object]] = []
            for quiz_id, quiz_type, quiz_data in rows:
                try:
                    decoded_data = json.loads(quiz_data)
                except (TypeError, json.JSONDecodeError) as error:
                    raise RuntimeError(
                        f"Saved quiz {quiz_id} contains invalid quiz data."
                    ) from error
                if not isinstance(decoded_data, list):
                    raise RuntimeError(
                        f"Saved quiz {quiz_id} contains invalid quiz data."
                    )
                quizzes.append(
                    {
                        "quiz_id": int(quiz_id),
                        "quiz_type": str(quiz_type),
                        "quiz_data": decoded_data,
                    }
                )
            return quizzes
        finally:
            cursor.close()
    finally:
        connection.close()


def get_saved_quiz(quiz_id: int) -> dict[str, object] | None:
    """Return a saved quiz by ID, with its JSON question data decoded."""
    config = database_config()
    config["database"] = "sirdomq"
    connection = mysql.connector.connect(**config)
    try:
        cursor = connection.cursor()
        try:
            cursor.execute(
                "SELECT quiz_ID, Quiz_type, Quiz_data FROM quizzesq "
                "WHERE quiz_ID = %s LIMIT 1",
                (quiz_id,),
            )
            row = cursor.fetchone()
            if row is None:
                return None
            try:
                decoded_data = json.loads(row[2])
            except (TypeError, json.JSONDecodeError) as error:
                raise RuntimeError(
                    f"Saved quiz {row[0]} contains invalid quiz data."
                ) from error
            if not isinstance(decoded_data, list):
                raise RuntimeError(f"Saved quiz {row[0]} contains invalid quiz data.")
            return {
                "quiz_id": int(row[0]),
                "quiz_type": str(row[1]),
                "quiz_data": decoded_data,
            }
        finally:
            cursor.close()
    finally:
        connection.close()
