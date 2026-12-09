"""Browser-based ExamGuard account pages and request handling."""

from __future__ import annotations

import json
import os
from io import BytesIO
from html import escape
from http.server import BaseHTTPRequestHandler
from urllib.parse import parse_qs, urlsplit

import mysql.connector
import reportlab
from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER
from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import inch
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import Paragraph, SimpleDocTemplate

from database import (
    authenticate_user,
    count_quizzes,
    get_saved_quiz,
    get_saved_quizzes,
    register_user,
    save_quiz,
)


HOST = os.environ.get("EXAMGUARD_HOST", "127.0.0.1")
try:
    PORT = int(os.environ.get("PORT", "8000"))
except ValueError as error:
    raise RuntimeError("PORT must be a valid port number.") from error
if not 1 <= PORT <= 65535:
    raise RuntimeError("PORT must be between 1 and 65535.")
MAX_FORM_BYTES = 16_384
MAX_QUIZ_FORM_BYTES = 262_144


def quiz_pdf_url(quiz_id: int, server_address: tuple[object, ...]) -> str:
    """Build a PDF URL using a configured public base URL or the local server."""
    public_base_url = os.environ.get("EXAMGUARD_PUBLIC_URL", "").rstrip("/")
    if public_base_url:
        parsed_url = urlsplit(public_base_url)
        if (
            parsed_url.scheme not in ("http", "https")
            or not parsed_url.netloc
            or parsed_url.username is not None
            or parsed_url.password is not None
            or parsed_url.query
            or parsed_url.fragment
        ):
            raise RuntimeError("EXAMGUARD_PUBLIC_URL must be a valid public HTTP(S) URL.")
        try:
            parsed_url.port
        except ValueError as error:
            raise RuntimeError("EXAMGUARD_PUBLIC_URL contains an invalid port.") from error
        return f"{public_base_url}/quiz-pdf/{quiz_id}"

    host, port = server_address[:2]
    if host in ("0.0.0.0", "::"):
        host = "127.0.0.1"
    link_host = f"[{host}]" if isinstance(host, str) and ":" in host else host
    return f"http://{link_host}:{port}/quiz-pdf/{quiz_id}"


def parse_item_count(value: str) -> int | None:
    """Return a valid quiz item count, or None when it is outside 1-30."""
    if not value.isascii() or not value.isdigit():
        return None
    try:
        item_count = int(value)
    except ValueError:
        return None
    return item_count if 1 <= item_count <= 30 else None


def validate_quiz_data(
    quiz_type: str,
    raw_quiz_data: str,
) -> list[dict[str, object]] | None:
    """Validate the question groups sent by a quiz builder page."""
    if quiz_type not in ("true_false", "identification"):
        return None
    try:
        quiz_data = json.loads(raw_quiz_data)
    except json.JSONDecodeError:
        return None
    if not isinstance(quiz_data, list) or not 1 <= len(quiz_data) <= 30:
        return None

    validated_questions: list[dict[str, object]] = []
    covered_numbers: list[int] = []
    for entry in quiz_data:
        if not isinstance(entry, dict):
            return None
        question = entry.get("question")
        answer = entry.get("answer")
        numbers = entry.get("numbers")
        if (
            not isinstance(question, str)
            or not question.strip()
            or len(question) > 4000
            or not isinstance(numbers, list)
            or not 1 <= len(numbers) <= 3
            or any(
                type(number) is not int or not 1 <= number <= 30
                for number in numbers
            )
            or numbers != sorted(set(numbers))
        ):
            return None
        if len(numbers) > 1 and numbers != list(range(numbers[0], numbers[-1] + 1)):
            return None
        if quiz_type == "true_false":
            if (
                len(numbers) != 1
                or not isinstance(answer, str)
                or answer not in ("True", "False")
            ):
                return None
        elif len(numbers) == 1:
            if not isinstance(answer, str) or not answer.strip() or len(answer) > 4000:
                return None
        elif (
            not isinstance(answer, list)
            or not 3 <= len(answer) <= 5
            or any(
                not isinstance(value, str) or not value.strip() or len(value) > 4000
                for value in answer
            )
        ):
            return None

        covered_numbers.extend(numbers)
        validated_questions.append(
            {
                "numbers": numbers,
                "question": question.strip(),
                "answer": (
                    answer.strip()
                    if isinstance(answer, str)
                    else [value.strip() for value in answer]
                ),
            }
        )

    if (
        len(set(covered_numbers)) != len(covered_numbers)
        or sorted(covered_numbers) != list(range(1, max(covered_numbers) + 1))
    ):
        return None
    return validated_questions


def render_blank_page(username: str = "", item_count: int | None = None) -> bytes:
    """Render the quiz-making station."""
    full_name = username.strip()
    username_value = escape(full_name, quote=True)
    item_count_value = str(item_count) if item_count is not None else ""
    welcome_text = (
        f"Professor {escape(full_name)}"
        if full_name
        else "Professor"
    )
    page = b"""<!doctype html>
<html lang=\"en\">
<head>
  <meta charset=\"utf-8\">
  <meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">
  <title>EXAMGUARD</title>
  <style>
    :root {
      --bg: #303136;
      --panel: #9b2147;
      --panel-strong: #414247;
      --line: rgba(234, 219, 214, 0.3);
      --text: #eadbd6;
      --muted: #dec5c8;
      --primary: #b52e58;
      --primary-dark: #75152f;
      --accent: #f0bdc6;
      --success: #e2edcf;
      --shadow: 0 20px 50px rgba(68, 13, 34, 0.18);
    }

    * { box-sizing: border-box; }

    html, body {
      margin: 0;
      width: 100%;
      min-height: 100%;
      background-color: #303136;
      background-image:
        radial-gradient(ellipse at 15% 12%, rgba(181, 46, 88, 0.08), transparent 32%),
        radial-gradient(ellipse at 88% 85%, rgba(217, 168, 155, 0.14), transparent 35%),
        repeating-linear-gradient(0deg, transparent 0 42px, rgba(122, 31, 57, 0.035) 43px, transparent 44px),
        repeating-linear-gradient(90deg, transparent 0 42px, rgba(122, 31, 57, 0.035) 43px, transparent 44px);
    }

    body {
      min-height: 100vh;
      display: grid;
      place-items: center;
      padding: 32px 18px;
      font-family: "Segoe UI", Arial, sans-serif;
      color: var(--text);
    }

    .dashboard-shell {
      position: relative;
      display: flex;
      flex-direction: column;
      width: min(600px, 92vw);
      min-height: 620px;
      background: var(--panel);
      border: 1px solid var(--line);
      border-radius: 26px;
      box-shadow: var(--shadow);
      backdrop-filter: blur(10px);
      overflow: hidden;
    }

    .topbar {
      display: flex;
      align-items: center;
      justify-content: space-between;
      padding: 20px 28px;
      border-bottom: 1px solid var(--line);
      background: rgba(93, 19, 41, 0.25);
    }

    .brand {
      display: flex;
      align-items: center;
      gap: 12px;
      font-weight: 800;
      letter-spacing: 0.12em;
      text-transform: uppercase;
      font-size: 0.72rem;
    }

    .brand-mark {
      width: 40px;
      height: 40px;
      display: grid;
      place-items: center;
      border-radius: 12px;
      background: linear-gradient(135deg, var(--primary) 0%, var(--accent) 100%);
      color: white;
      box-shadow: 0 10px 20px rgba(122, 31, 57, 0.25);
      font-size: 1.2rem;
    }

    .status-pill {
      padding: 8px 12px;
      border-radius: 999px;
      background: rgba(56, 180, 138, 0.12);
      border: 1px solid rgba(56, 180, 138, 0.2);
      color: var(--success);
      font-size: 0.74rem;
      font-weight: 700;
      letter-spacing: 0.08em;
      text-transform: uppercase;
    }

    .content {
      display: flex;
      flex: 1;
      padding: 46px 28px 36px;
    }

    .hero {
      display: flex;
      flex: 1;
      flex-direction: column;
      justify-content: center;
    }

    .title-block {
      width: 100%;
      max-width: 500px;
      margin: auto;
      padding: 10px 10px 10px 2px;
    }

    .eyebrow {
      display: inline-block;
      padding: 7px 12px;
      border-radius: 999px;
      background: rgba(255, 248, 244, 0.14);
      color: #fff8f4;
      font-size: 0.72rem;
      font-weight: 700;
      letter-spacing: 0.09em;
      text-transform: uppercase;
      margin-bottom: 18px;
    }

    h1 {
      margin: 0;
      font-size: clamp(2.1rem, 4vw, 3.6rem);
      line-height: 1.05;
      letter-spacing: -0.05em;
      text-transform: uppercase;
      font-weight: 900;
    }

    .subtitle {
      margin: 18px 0 0;
      color: var(--muted);
      font-size: 1.02rem;
      line-height: 1.7;
      max-width: 540px;
    }

    .item-count-field {
      margin-top: 24px;
    }

    .item-count-field label {
      display: block;
      margin-bottom: 9px;
      color: var(--text);
      font-size: 0.9rem;
      font-weight: 700;
    }

    .item-count-field input {
      width: 100%;
      min-height: 52px;
      padding: 12px 14px;
      border: 1px solid var(--line);
      border-radius: 10px;
      background: #fffaf7;
      color: #32151e;
      font: inherit;
    }

    .item-count-field input:focus-visible {
      border-color: var(--primary);
      outline: 3px solid rgba(240, 189, 198, 0.65);
    }

    .actions {
      display: flex;
      flex-direction: column;
      gap: 18px;
      margin-top: 30px;
    }

    .return-form { margin: 24px 0 0; }
    .return-button {
      display: inline-flex;
      min-height: 46px;
      align-items: center;
      justify-content: center;
      padding: 10px 18px;
      border: 1px solid var(--line);
      border-radius: 10px;
      background: #fffaf7;
      color: #32151e;
      font-size: 0.9rem;
      font-weight: 700;
      text-decoration: none;
      transition: background 0.18s ease, transform 0.18s ease;
    }
    .return-button:hover {
      background: #fff;
      transform: translateY(-1px);
    }
    .return-button:focus-visible {
      outline: 3px solid var(--accent);
      outline-offset: 3px;
    }

    button {
      width: 100%;
      min-height: 92px;
      padding: 20px 22px;
      border: none;
      border-radius: 14px;
      background: linear-gradient(135deg, var(--primary) 0%, var(--primary-dark) 100%);
      color: white;
      font-size: 1.05rem;
      font-weight: 700;
      cursor: pointer;
      transition: transform 0.18s ease, box-shadow 0.18s ease, filter 0.18s ease;
      box-shadow: 0 16px 28px rgba(117, 21, 47, 0.28);
    }

    .return-button {
      width: auto;
      min-height: 46px;
      padding: 10px 18px;
      border: 1px solid var(--line);
      background: #fffaf7;
      color: #32151e;
      font-size: 0.9rem;
      box-shadow: none;
    }

    .return-button:hover {
      background: #fff;
      box-shadow: none;
    }

    button:hover {
      transform: translateY(-2px);
      filter: brightness(1.02);
      box-shadow: 0 20px 34px rgba(117, 21, 47, 0.34);
    }

    .actions button:nth-child(2) {
      background: linear-gradient(135deg, #b52e58 0%, #75152f 100%);
    }

    @media (max-width: 680px) {
      .topbar {
        padding: 16px 18px;
      }

      .content {
        padding: 28px 18px 24px;
      }
    }
    body { background: #303136; }
    .dashboard-shell { background: #9b2147; color: #fff8f4; }
    .topbar { background: rgba(93, 19, 41, 0.3); }
    .eyebrow { background: rgba(234, 219, 214, 0.14); color: #eadbd6; }
    .subtitle, .item-count-field label { color: #dec5c8; }
    .item-count-field input { background: #414247; color: #eadbd6; }
    .return-button { background: #414247; color: #eadbd6; }
    button { background: linear-gradient(135deg, #b52e58, #75152f); }
    button:hover { box-shadow: 0 20px 34px rgba(117, 21, 47, 0.34); }
    .actions button:nth-child(2) { background: linear-gradient(135deg, #b52e58, #75152f); }
    .dashboard-shell { width: min(900px, 94vw); min-height: 0; height: auto; }
    .content { padding: 12px 24px; }
    .title-block { max-width: 100%; }
    .quiz-type-form { display: grid; grid-template-columns: minmax(200px, 0.8fr) minmax(0, 1.2fr); align-items: end; gap: 10px; }
    .actions { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 8px; margin-top: 0; }
    button { min-height: 56px; }
    .return-form { margin-top: 8px; }
    @media (max-width: 720px) {
      .content { padding: 24px 20px; }
      .quiz-type-form { grid-template-columns: 1fr; gap: 12px; }
      .actions { grid-template-columns: 1fr; }
    }
  </style>
</head>
<body>
  <main class="dashboard-shell">
    <div class="topbar">
      <div class="brand">
        <span class="brand-mark">E</span>
        <span>EXAMGUARD</span>
      </div>
      <span class="status-pill">Secure mode</span>
    </div>

    <div class="content">
      <div class="hero">
        <div class="title-block">
          <span class="eyebrow">Assessment portal</span>
          <h1>Welcome to the Quiz-Making station!</h1>
          <p class="subtitle">WELCOME_TEXT</p>

          <form class="quiz-type-form" action="/build-quiz" method="post">
            <input type="hidden" name="username" value="USERNAME_VALUE">
            <div class="item-count-field">
              <label for="item-count">Number of items</label>
              <input id="item-count" name="item_count" type="number" min="1" max="30" step="1"
                     value="ITEM_COUNT_VALUE" placeholder="Enter the number of quiz items" required>
            </div>
            <div class="actions">
              <button type="submit" name="quiz_type" value="true_false">True or False</button>
              <button type="submit" name="quiz_type" value="identification">Identification</button>
            </div>
          </form>
          <form class="return-form" action="/home" method="post">
            <input type="hidden" name="username" value="USERNAME_VALUE">
            <button class="return-button" type="submit">Return to quiz library</button>
          </form>
        </div>

      </div>
    </div>
  </main>
  <script>
    const itemCount = document.getElementById("item-count");
    itemCount.addEventListener("input", () => {
      if (Number(itemCount.value) > 30) {
        itemCount.value = "30";
      }
    });
  </script>
</body>
</html>
"""
    return (
        page.replace(b"WELCOME_TEXT", welcome_text.encode("utf-8"))
        .replace(b"USERNAME_VALUE", username_value.encode("utf-8"))
        .replace(b"ITEM_COUNT_VALUE", item_count_value.encode("ascii"))
    )


def render_quiz_builder(username: str, quiz_type: str, item_count: int) -> bytes:
    """Render the selected quiz type with one question field per item."""
    full_name = username.strip()
    username_value = escape(full_name, quote=True)
    welcome_text = f"Professor {escape(full_name)}" if full_name else "Professor"
    quiz_title = "True or False" if quiz_type == "true_false" else "Identification"
    answer_choices_template = (
        """<div class="answer-choices" role="group" aria-label="Choose True or False">
            <button class="answer-choice" type="button" data-answer="True"
                    aria-pressed="false">True</button>
            <button class="answer-choice" type="button" data-answer="False"
                    aria-pressed="false">False</button>
          </div>"""
        if quiz_type == "true_false"
        else ""
    )
    answer_field_template = (
        """{answer_choices}"""
        if quiz_type == "true_false"
        else """<label for="answer-{number}">Answer</label>
          <textarea class="answer-box" id="answer-{number}" name="answer_{number}"
                    rows="2" required placeholder="Enter the correct answer"></textarea>"""
    )
    question_fields = "".join(
        f"""<div class="question-field" data-question-number="{number}" data-order="{number}">
          <label for="question-{number}">Question {number}</label>
          <textarea id="question-{number}" name="question_{number}"
                    rows="2" required placeholder="Write question {number} here"></textarea>
          {answer_field_template.format(number=number, answer_choices=answer_choices_template.format(number=number))}
        </div>"""
        for number in range(1, item_count + 1)
    )
    link_controls = ""
    if quiz_type == "identification":
        number_options = "".join(
            f"""<label class="number-option" for="link-number-{number}">
              <input id="link-number-{number}" type="checkbox" value="{number}">
              <span>{number}</span>
            </label>"""
            for number in range(1, item_count + 1)
        )
        link_controls = f"""<section class="link-controls" aria-labelledby="link-heading">
          <h2 id="link-heading">Combine question numbers</h2>
          <p>Select 2 or 3 numbers to give them one shared question.</p>
          <div class="number-options">{number_options}</div>
          <button class="link-button" id="link-selected" type="button" disabled>
            Link selected numbers
          </button>
          <p class="link-message" id="link-message" aria-live="polite"></p>
        </section>"""
    page = b"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>EXAMGUARD | QUIZ_TITLE quiz</title>
  <style>
    * { box-sizing: border-box; }
    body {
      min-height: 100vh;
      margin: 0;
      display: grid;
      place-items: center;
      padding: 32px 18px;
      background-color: #303136;
      background-image:
        radial-gradient(ellipse at 15% 12%, rgba(181, 46, 88, 0.08), transparent 32%),
        radial-gradient(ellipse at 88% 85%, rgba(217, 168, 155, 0.14), transparent 35%),
        repeating-linear-gradient(0deg, transparent 0 42px, rgba(122, 31, 57, 0.035) 43px, transparent 44px),
        repeating-linear-gradient(90deg, transparent 0 42px, rgba(122, 31, 57, 0.035) 43px, transparent 44px);
      color: #2d1a1d;
      font-family: "Segoe UI", Arial, sans-serif;
    }
    .builder {
      display: flex;
      width: min(600px, 92vw);
      min-height: 620px;
      flex-direction: column;
      overflow: hidden;
      border: 1px solid rgba(122, 31, 57, 0.18);
      border-radius: 26px;
      background: rgba(255, 249, 246, 0.9);
      box-shadow: 0 20px 50px rgba(45, 13, 24, 0.16);
    }
    .topbar {
      display: flex;
      align-items: center;
      justify-content: space-between;
      padding: 20px 28px;
      border-bottom: 1px solid rgba(128, 151, 196, 0.26);
      background: rgba(255, 255, 255, 0.5);
    }
    .brand {
      display: flex;
      align-items: center;
      gap: 12px;
      font-size: 0.72rem;
      font-weight: 800;
      letter-spacing: 0.12em;
    }
    .brand-mark {
      display: grid;
      width: 40px;
      height: 40px;
      place-items: center;
      border-radius: 12px;
      background: linear-gradient(135deg, #7a1f39, #d9a89b);
      color: white;
      font-size: 1.2rem;
    }
    .content {
      display: flex;
      flex: 1;
      flex-direction: column;
      padding: 36px 30px 30px;
    }
    .eyebrow {
      display: inline-block;
      align-self: flex-start;
      margin-bottom: 16px;
      padding: 7px 12px;
      border-radius: 999px;
      background: rgba(122, 31, 57, 0.08);
      color: #7a1f39;
      font-size: 0.72rem;
      font-weight: 700;
      letter-spacing: 0.09em;
      text-transform: uppercase;
    }
    h1 {
      margin: 0;
      font-size: clamp(1.8rem, 4vw, 2.6rem);
      line-height: 1.1;
      text-transform: uppercase;
    }
    .subtitle {
      margin: 12px 0 24px;
      color: #6b4f54;
    }
    .question-list {
      display: grid;
      gap: 18px;
    }
    .link-controls {
      margin: 0 0 24px;
      padding: 18px;
      border: 1px solid rgba(122, 31, 57, 0.18);
      border-radius: 14px;
      background: rgba(255, 246, 242, 0.8);
    }
    .link-controls h2 {
      margin: 0;
      font-size: 1rem;
    }
    .link-controls p {
      margin: 8px 0 14px;
      color: #6b4f54;
      font-size: 0.9rem;
      line-height: 1.5;
    }
    .number-options {
      display: flex;
      flex-wrap: wrap;
      gap: 8px;
    }
    .number-option {
      display: inline-flex;
      min-width: 48px;
      min-height: 42px;
      align-items: center;
      justify-content: center;
      gap: 6px;
      padding: 6px 10px;
      border: 1px solid rgba(122, 31, 57, 0.18);
      border-radius: 9px;
      background: #fffaf7;
      color: #2d1a1d;
      cursor: pointer;
      font-weight: 700;
    }
    .number-option input { margin: 0; accent-color: #7a1f39; }
    .number-option:has(input:checked) {
      border-color: #7a1f39;
      background: #f3e1df;
    }
    .link-button {
      min-height: 42px;
      margin-top: 14px;
      padding: 9px 14px;
      border: 0;
      border-radius: 9px;
      background: #7a1f39;
      color: #fff;
      cursor: pointer;
      font: inherit;
      font-weight: 700;
    }
    .link-button:disabled {
      background: #9aa8c2;
      cursor: not-allowed;
    }
    .link-message { min-height: 1.4em; margin-bottom: 0 !important; }
    .question-field label {
      display: block;
      margin-bottom: 8px;
      color: #2d1a1d;
      font-size: 0.92rem;
      font-weight: 700;
    }
    textarea {
      display: block;
      width: 100%;
      min-height: 68px;
      resize: vertical;
      padding: 10px 12px;
      border: 1px solid rgba(122, 31, 57, 0.18);
      border-radius: 10px;
      background: #fffaf7;
      color: #2d1a1d;
      font: inherit;
      line-height: 1.5;
    }
    textarea:focus-visible {
      border-color: #7a1f39;
      outline: 3px solid rgba(122, 31, 57, 0.16);
    }
    textarea.answer-box {
      margin-top: 10px;
      border-color: #5d1329;
      background: #5d1329;
      color: #f9f0ed;
    }
    textarea.answer-box::placeholder { color: #e4c8c2; }
    textarea.answer-box:focus-visible {
      border-color: #d9a89b;
      outline-color: rgba(122, 31, 57, 0.25);
    }
    .answer-choices {
      display: flex;
      gap: 10px;
      margin-top: 10px;
    }
    .answer-choice {
      min-width: 88px;
      min-height: 40px;
      padding: 8px 14px;
      border: 1px solid #7a1f39;
      border-radius: 9px;
      background: #fffaf7;
      color: #5d1329;
      cursor: pointer;
      font: inherit;
      font-weight: 700;
    }
    .answer-choice[aria-pressed="true"] {
      border-color: #7a1f39;
      background: #7a1f39;
      color: #fff;
      box-shadow: 0 0 0 3px rgba(122, 31, 57, 0.18), 0 0 18px rgba(122, 31, 57, 0.35);
    }
    .answer-choice:focus-visible {
      outline: 3px solid rgba(122, 31, 57, 0.3);
      outline-offset: 2px;
    }
    .builder-actions {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      justify-content: space-between;
      gap: 12px;
      margin-top: 24px;
    }
    .save-button,
    .primary-button,
    .secondary-button {
      min-height: 46px;
      padding: 10px 16px;
      border: 0;
      border-radius: 10px;
      cursor: pointer;
      font: inherit;
      font-weight: 700;
      transition: transform 0.18s ease, filter 0.18s ease;
    }
    .save-button,
    .primary-button {
      background: linear-gradient(135deg, #7a1f39 0%, #5d1329 100%);
      color: #fff;
      box-shadow: 0 12px 24px rgba(122, 31, 57, 0.2);
    }
    .save-button:hover,
    .primary-button:hover,
    .secondary-button:hover {
      transform: translateY(-1px);
      filter: brightness(1.02);
    }
    .secondary-button {
      border: 1px solid rgba(122, 31, 57, 0.18);
      background: rgba(255, 249, 246, 0.75);
      color: #2d1a1d;
    }
    .return-button {
      display: inline-flex;
      min-height: 44px;
      align-items: center;
      justify-content: center;
      align-self: flex-start;
      padding: 10px 16px;
      border: 1px solid rgba(122, 31, 57, 0.18);
      border-radius: 10px;
      background: rgba(255, 249, 246, 0.75);
      color: #2d1a1d;
      font-size: 0.9rem;
      font-weight: 700;
      text-decoration: none;
    }
    .return-button:hover { background: #fffaf7; }
    .return-button:focus-visible {
      outline: 3px solid #d9a89b;
      outline-offset: 3px;
    }
    .modal {
      position: fixed;
      inset: 0;
      display: none;
      align-items: center;
      justify-content: center;
      padding: 20px;
      background: rgba(5, 11, 22, 0.48);
      z-index: 20;
    }
    .modal.visible { display: flex; }
    .modal-card {
      width: min(100%, 420px);
      padding: 24px 22px 18px;
      border-radius: 16px;
      background: #fff;
      box-shadow: 0 28px 55px rgba(18, 35, 64, 0.2);
    }
    .modal-card h2 {
      margin: 0;
      font-size: 1.35rem;
      color: #2d1a1d;
    }
    .modal-card p {
      margin: 12px 0 18px;
      color: #6b4f54;
      line-height: 1.6;
    }
    .modal-actions {
      display: flex;
      justify-content: flex-end;
      gap: 10px;
      flex-wrap: wrap;
    }
    .save-status {
      margin-top: 14px;
      min-height: 1.4em;
      color: #617b59;
      font-weight: 700;
    }
    .save-status.error { color: #a63838; }
    @media (max-width: 600px) {
      .topbar { padding: 16px 18px; }
      .content { padding: 28px 18px 24px; }
    }
    body { background: #303136; color: #eadbd6; }
    .builder { background: #9b2147; color: #eadbd6; }
    .topbar { border-color: rgba(234, 219, 214, 0.28); background: rgba(93, 19, 41, 0.3); }
    .brand-mark { background: linear-gradient(135deg, #b52e58, #75152f); }
    .eyebrow { background: rgba(234, 219, 214, 0.14); color: #eadbd6; }
    .subtitle, .link-controls p, .question-field label { color: #dec5c8; }
    .link-controls { border-color: rgba(234, 219, 214, 0.24); background: #75152f; }
    .number-option, textarea, .answer-choice { border-color: rgba(234, 219, 214, 0.24); background: #414247; color: #eadbd6; }
    .number-option:has(input:checked), .answer-choice[aria-pressed="true"] { border-color: #ef7595; background: #b52e58; color: #eadbd6; }
    .link-button, .save-button, .primary-button { background: linear-gradient(135deg, #bd315d, #861a39); }
    .link-button:disabled { background: #d7c6c4; color: #6b5559; }
    textarea.answer-box { border-color: #75152f; background: #75152f; color: #eadbd6; }
    textarea.answer-box::placeholder { color: #f0bdc6; }
    .secondary-button, .return-button { border-color: rgba(234, 219, 214, 0.45); background: #414247; color: #eadbd6; }
    .return-button:hover { background: #505157; }
    .modal { background: rgba(48, 9, 24, 0.58); }
    .modal-card { background: #414247; color: #eadbd6; }
    .modal-card h2, .modal-card p { color: #eadbd6; }
    .save-status { color: #e2edcf; }
    .builder { width: min(1440px, 96vw); height: auto; max-height: none; min-height: 0; }
    .content { min-height: 0; overflow: hidden; padding: 8px 18px; }
    .eyebrow { margin-bottom: 5px; padding: 5px 10px; }
    h1 { font-size: clamp(1.5rem, 3vw, 2.2rem); }
    .subtitle { margin: 4px 0 6px; }
    .link-controls { display: grid; grid-template-columns: minmax(0, 1fr) auto; align-items: center; gap: 5px 10px; margin-bottom: 6px; padding: 6px 10px; }
    .link-controls p { grid-column: 1 / -1; margin: 0; }
    .number-options { grid-column: 1 / -1; min-width: 0; flex-wrap: nowrap; overflow-x: auto; gap: 5px; }
    .number-option { min-width: 36px; min-height: 30px; padding: 3px 7px; }
    .link-button { grid-column: 2; justify-self: end; margin-top: 0; }
    .link-message { grid-column: 1 / -1; min-height: 0; }
    .question-list { height: 170px; grid-template-rows: minmax(0, 1fr); grid-auto-flow: column; grid-auto-columns: minmax(270px, 1fr); gap: 7px; overflow-x: auto; overflow-y: hidden; }
    .question-list:has(.shared-question-field) { height: auto; min-height: 170px; grid-template-rows: auto; overflow-y: visible; }
    .question-field { display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, 1.2fr); align-content: start; align-items: center; gap: 4px 7px; padding: 6px; border: 1px solid rgba(234, 219, 214, 0.2); border-radius: 8px; background: #75152f; }
    .shared-question-field .shared-answer-instructions { grid-column: 1 / -1; margin: 0; }
    .question-field label[for^="question-"] { grid-column: 1 / -1; margin: 0; }
    .question-field > textarea:not(.answer-box), .answer-choices { grid-column: 1 / -1; }
    .question-field textarea { min-height: 34px; padding: 5px 7px; }
    .question-field textarea.answer-box { margin-top: 0; }
    .answer-choices { margin-top: 0; }
    .answer-choice { min-height: 30px; padding: 4px 8px; }
    .builder-actions { margin-top: 6px; }
    @media (max-width: 720px) {
      .builder { width: 96vw; height: auto; max-height: none; min-height: 0; overflow: visible; }
      .content { overflow: visible; padding: 14px; }
      .link-controls { grid-template-columns: 1fr; }
      .question-list { height: 150px; grid-template-rows: minmax(0, 1fr); grid-auto-columns: minmax(250px, 82vw); }
    }
  </style>
</head>
<body>
  <main class="builder">
    <header class="topbar">
      <div class="brand">
        <span class="brand-mark" aria-hidden="true">E</span>
        <span>EXAMGUARD</span>
      </div>
      <span>QUIZ_TITLE quiz</span>
    </header>
    <section class="content">
      <span class="eyebrow">Quiz builder</span>
      <h1>QUIZ_TITLE</h1>
      <p class="subtitle">WELCOME_TEXT | ITEM_COUNT_VALUE questions</p>
      LINK_CONTROLS
      <div class="question-list">QUESTION_FIELDS</div>
      <div class="builder-actions">
        <button class="save-button" id="save-quiz-button" type="button">Save quiz</button>
        <form action="/quiz-maker" method="post">
          <input type="hidden" name="username" value="USERNAME_VALUE">
          <input type="hidden" name="item_count" value="ITEM_COUNT_VALUE">
          <button class="return-button" type="submit">Return to quiz-making station</button>
        </form>
      </div>
      <div class="save-status" id="save-status" aria-live="polite"></div>
    </section>
  </main>
  <div class="modal" id="save-quiz-modal" role="dialog" aria-modal="true" aria-labelledby="save-title">
    <div class="modal-card">
      <input id="save-username" type="hidden" value="USERNAME_VALUE">
      <input id="quiz-type" type="hidden" value="QUIZ_TYPE">
      <h2 id="save-title">Save quiz?</h2>
      <p>Would you like to save this QUIZ_TITLE quiz now?</p>
      <div class="modal-actions">
        <button class="secondary-button" id="cancel-save" type="button">Continue editing</button>
        <button class="primary-button" id="confirm-save" type="button">Yes, save quiz</button>
      </div>
      <p class="save-status" id="modal-save-status" aria-live="polite"></p>
    </div>
  </div>
  <script>
    const numberOptions = document.querySelectorAll(".number-option input");
    const linkButton = document.getElementById("link-selected");
    const linkMessage = document.getElementById("link-message");
    const questionList = document.querySelector(".question-list");
    const saveQuizButton = document.getElementById("save-quiz-button");
    const saveModal = document.getElementById("save-quiz-modal");
    const cancelSave = document.getElementById("cancel-save");
    const confirmSave = document.getElementById("confirm-save");
    const saveStatus = document.getElementById("save-status");
    const modalSaveStatus = document.getElementById("modal-save-status");

    if (
      saveQuizButton &&
      saveModal &&
      cancelSave &&
      confirmSave &&
      saveStatus &&
      modalSaveStatus
    ) {
      const getValidationMessages = () => {
        const fields = questionList
          ? Array.from(questionList.querySelectorAll(".question-field"))
          : [];
        const missingQuestions = fields.some((field) => {
          const question = field.querySelector('textarea[name^="question_"]');
          return !question || question.value.trim() === "";
        });
        const missingAnswers = fields.some((field) => {
          const answerChoices = field.querySelector(".answer-choices");
          if (answerChoices) {
            return !answerChoices.querySelector(
              '.answer-choice[aria-pressed="true"]'
            );
          }
          const answers = Array.from(
            field.querySelectorAll('textarea[name^="answer_"]')
          ).map((answer) => answer.value.trim());
          if (answers.length > 1) {
            return answers.filter(Boolean).length < 3;
          }
          return answers.length === 0 || answers[0] === "";
        });
        const messages = [];
        if (missingQuestions) {
          messages.push("Please add the questions.");
        }
        if (missingAnswers) {
          messages.push("Please choose the answers.");
        }
        return messages;
      };

      const showValidationMessages = () => {
        const messages = getValidationMessages();
        modalSaveStatus.classList.toggle("error", messages.length > 0);
        modalSaveStatus.textContent = messages.join(" ");
        return messages.length === 0;
      };

      const openSaveModal = () => {
        if (showValidationMessages()) {
          modalSaveStatus.textContent = "";
        }
        saveModal.classList.add("visible");
      };

      const closeSaveModal = () => {
        saveModal.classList.remove("visible");
      };

      saveQuizButton.addEventListener("click", openSaveModal);
      cancelSave.addEventListener("click", closeSaveModal);
      saveModal.addEventListener("click", (event) => {
        if (event.target === saveModal) {
          closeSaveModal();
        }
      });
      questionList?.addEventListener("input", () => {
        if (saveModal.classList.contains("visible")) {
          showValidationMessages();
        }
      });
      questionList?.addEventListener("click", (event) => {
        const choice = event.target.closest(".answer-choice");
        if (!choice) {
          return;
        }
        choice.parentElement.querySelectorAll(".answer-choice").forEach((button) => {
          button.setAttribute("aria-pressed", String(button === choice));
        });
        if (saveModal.classList.contains("visible")) {
          showValidationMessages();
        }
      });
      confirmSave.addEventListener("click", async () => {
        if (!showValidationMessages()) {
          return;
        }
        modalSaveStatus.classList.remove("error");
        modalSaveStatus.textContent = "";
        const quizData = Array.from(
          questionList.querySelectorAll(".question-field")
        ).map((field) => {
          const questionField = field.querySelector('textarea[name^="question_"]');
          const answerFields = Array.from(
            field.querySelectorAll('textarea[name^="answer_"]')
          );
          const selectedAnswer = field.querySelector(
            '.answer-choice[aria-pressed="true"]'
          );
          const answers = answerFields
            .map((answerField) => answerField.value.trim())
            .filter(Boolean);
          return {
            numbers: questionField.name
              .slice("question_".length)
              .split("_")
              .map(Number),
            question: questionField.value.trim(),
            answer: selectedAnswer
              ? selectedAnswer.dataset.answer
              : answers.length === 1
                ? answers[0]
                : answers,
          };
        });
        const formBody = new URLSearchParams({
          username: document.getElementById("save-username").value,
          quiz_type: document.getElementById("quiz-type").value,
          quiz_data: JSON.stringify(quizData),
        });

        confirmSave.disabled = true;
        modalSaveStatus.textContent = "Saving quiz...";
        try {
          const response = await fetch("/save-quiz", {
            method: "POST",
            headers: {
              "Content-Type": "application/x-www-form-urlencoded",
            },
            body: formBody,
          });
          const result = await response.json();
          if (!response.ok) {
            throw new Error(result.error || "The quiz could not be saved.");
          }

          const finalDashboardForm = document.createElement("form");
          finalDashboardForm.method = "post";
          finalDashboardForm.action = "/final-dashboard";
          const usernameField = document.createElement("input");
          usernameField.type = "hidden";
          usernameField.name = "username";
          usernameField.value = document.getElementById("save-username").value;
          finalDashboardForm.append(usernameField);
          document.body.append(finalDashboardForm);
          finalDashboardForm.submit();
        } catch (error) {
          console.error("Quiz save failed:", error);
          modalSaveStatus.classList.add("error");
          modalSaveStatus.textContent =
            error instanceof Error
              ? error.message
              : "Could not save the quiz. Please try again.";
        } finally {
          confirmSave.disabled = false;
        }
      });
    }

    if (linkButton && linkMessage && questionList) {
      const areConsecutive = (numbers) => {
        const ordered = numbers
          .map(Number)
          .sort((first, second) => first - second);
        return ordered.every(
          (number, index) => index === 0 || number === ordered[index - 1] + 1
        );
      };

      const updateLinkButton = () => {
        const numbers = Array.from(
          document.querySelectorAll(".number-option input:checked")
        ).map((option) => option.value);
        const validCount = numbers.length >= 2 && numbers.length <= 3;
        const consecutive = validCount && areConsecutive(numbers);
        linkButton.disabled = !consecutive;
        if (numbers.length > 3) {
          linkMessage.textContent = "Choose no more than 3 numbers.";
        } else if (validCount && !consecutive) {
          linkMessage.textContent = "Choose consecutive numbers, such as 1 and 2.";
        } else {
          linkMessage.textContent = "";
        }
      };

      numberOptions.forEach((option) => {
        option.addEventListener("change", updateLinkButton);
      });

      linkButton.addEventListener("click", () => {
        const selected = Array.from(
          document.querySelectorAll(".number-option input:checked")
        );
        if (selected.length < 2 || selected.length > 3) {
          linkMessage.textContent = "Select 2 or 3 numbers to link.";
          return;
        }

        const numbers = selected
          .map((option) => option.value)
          .sort((first, second) => Number(first) - Number(second));
        if (!areConsecutive(numbers)) {
          linkMessage.textContent =
            "Choose consecutive numbers, such as 1, 2, and 3.";
          return;
        }

        const originalFields = numbers.map((number) =>
          questionList.querySelector(
            '[data-question-number="' + number + '"]'
          )
        );
        if (originalFields.some((field) => field === null)) {
          linkMessage.textContent = "One or more selected numbers are already linked.";
          return;
        }

        const sharedField = document.createElement("div");
        sharedField.className = "question-field shared-question-field";
        sharedField.dataset.order = numbers[0];
        const sharedLabel = document.createElement("label");
        sharedLabel.htmlFor = "question-" + numbers.join("-");
        sharedLabel.textContent =
          "Question " + numbers[0] + " (shared with " + numbers.slice(1).join(", ") + ")";
        const sharedQuestion = document.createElement("textarea");
        sharedQuestion.id = sharedLabel.htmlFor;
        sharedQuestion.name = "question_" + numbers.join("_");
        sharedQuestion.rows = 2;
        sharedQuestion.required = true;
        sharedQuestion.placeholder = "Write one question for numbers " + numbers.join(", ");
        const answerInstructions = document.createElement("p");
        answerInstructions.className = "shared-answer-instructions";
        answerInstructions.textContent =
          "Enter at least three acceptable answers. You can leave the other boxes empty; answers can be given in any order.";
        const sharedAnswers = Array.from({ length: 5 }, (_, index) => {
          const answer = document.createElement("textarea");
          answer.className = "answer-box";
          answer.id = "answer-" + numbers.join("-") + "-" + (index + 1);
          answer.name = "answer_" + numbers.join("_") + "_" + (index + 1);
          answer.setAttribute(
            "aria-label",
            "Acceptable answer " + (index + 1) + " for questions " + numbers.join(", ")
          );
          answer.rows = 2;
          answer.required = false;
          answer.placeholder = "Enter acceptable answer " + (index + 1);
          return answer;
        });
        sharedField.append(
          sharedLabel,
          sharedQuestion,
          answerInstructions,
          ...sharedAnswers
        );
        questionList.insertBefore(sharedField, originalFields[0]);
        originalFields.forEach((field) => field.remove());

        selected.forEach((option) => {
          option.checked = false;
          option.disabled = true;
          option.closest(".number-option").setAttribute("aria-disabled", "true");
        });
        Array.from(questionList.children)
          .sort((first, second) =>
            Number(first.dataset.order) - Number(second.dataset.order)
          )
          .forEach((field) => questionList.append(field));
        linkMessage.textContent =
          "Numbers " + numbers.join(", ") + " now share one question.";
        updateLinkButton();
      });
    }
  </script>
</body>
</html>
"""
    return (
        page.replace(b"QUIZ_TITLE", quiz_title.encode("ascii"))
        .replace(b"WELCOME_TEXT", welcome_text.encode("utf-8"))
        .replace(b"ITEM_COUNT_VALUE", str(item_count).encode("ascii"))
        .replace(b"LINK_CONTROLS", link_controls.encode("utf-8"))
        .replace(b"QUESTION_FIELDS", question_fields.encode("utf-8"))
        .replace(b"USERNAME_VALUE", username_value.encode("utf-8"))
        .replace(b"QUIZ_TYPE", quiz_type.encode("ascii"))
    )


def render_quiz_dashboard(username: str = "", quiz_count: int = 0) -> bytes:
    """Render the post-login dashboard with the current quiz count."""
    full_name = username.strip()
    welcome_text = f"Professor {escape(full_name)}" if full_name else "Professor"
    username_value = escape(full_name, quote=True)
    page = b"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>EXAMGUARD | Your quizzes</title>
  <style>
    * { box-sizing: border-box; }
    body {
      min-height: 100vh;
      margin: 0;
      display: grid;
      place-items: center;
      padding: 32px 18px;
      background-color: #303136;
      background-image:
        radial-gradient(ellipse at 15% 12%, rgba(181, 46, 88, 0.08), transparent 32%),
        radial-gradient(ellipse at 88% 85%, rgba(217, 168, 155, 0.14), transparent 35%),
        repeating-linear-gradient(0deg, transparent 0 42px, rgba(122, 31, 57, 0.035) 43px, transparent 44px),
        repeating-linear-gradient(90deg, transparent 0 42px, rgba(122, 31, 57, 0.035) 43px, transparent 44px);
      color: #2d1a1d;
      font-family: "Segoe UI", Arial, sans-serif;
    }
    .dashboard {
      display: flex;
      flex-direction: column;
      width: min(600px, 92vw);
      min-height: 620px;
      overflow: hidden;
      border: 1px solid rgba(122, 31, 57, 0.18);
      border-radius: 26px;
      background: rgba(255, 249, 246, 0.88);
      box-shadow: 0 20px 50px rgba(45, 13, 24, 0.12);
    }
    .topbar {
      display: flex;
      align-items: center;
      justify-content: space-between;
      padding: 20px 28px;
      border-bottom: 1px solid rgba(122, 31, 57, 0.18);
      background: rgba(255, 249, 246, 0.45);
    }
    .brand {
      display: flex;
      align-items: center;
      gap: 12px;
      font-size: 0.72rem;
      font-weight: 800;
      letter-spacing: 0.12em;
    }
    .brand-mark {
      display: grid;
      width: 40px;
      height: 40px;
      place-items: center;
      border-radius: 12px;
      background: linear-gradient(135deg, #7a1f39, #d9a89b);
      box-shadow: 0 10px 20px rgba(122, 31, 57, 0.25);
      color: white;
      font-size: 1.2rem;
    }
    .content {
      display: flex;
      flex: 1;
      flex-direction: column;
      justify-content: center;
      padding: 46px 30px 40px;
    }
    .eyebrow {
      display: inline-block;
      margin-bottom: 18px;
      padding: 7px 12px;
      border-radius: 999px;
      background: rgba(122, 31, 57, 0.08);
      color: #7a1f39;
      font-size: 0.72rem;
      font-weight: 700;
      letter-spacing: 0.09em;
      text-transform: uppercase;
    }
    h1 {
      margin: 0;
      font-size: clamp(2.1rem, 4vw, 3.6rem);
      line-height: 1.05;
      letter-spacing: -0.05em;
      text-transform: uppercase;
    }
    .subtitle {
      margin: 18px 0 30px;
      color: #6b4f54;
      font-size: 1.02rem;
    }
    .quiz-card {
      position: relative;
      display: flex;
      min-height: 300px;
      flex-direction: column;
      align-items: center;
      justify-content: center;
      gap: 24px;
      padding: 24px;
      border: 1px solid rgba(122, 31, 57, 0.18);
      border-radius: 20px;
      background: linear-gradient(135deg, #fffaf7, #f4eae6);
      text-align: center;
    }
    .count-label {
      margin: 0 0 5px;
      color: #6b4f54;
      font-size: 0.82rem;
      font-weight: 700;
      letter-spacing: 0.08em;
      text-transform: uppercase;
    }
    .quiz-count {
      margin: 0;
      color: #2d1a1d;
      font-size: 2.5rem;
      font-weight: 800;
    }
    .add-quiz-form {
      position: absolute;
      top: 50%;
      left: 24px;
      margin: 0;
      transform: translateY(-50%);
    }
    .add-quiz {
      display: grid;
      width: 76px;
      height: 76px;
      place-items: center;
      border: 0;
      border-radius: 18px;
      background: linear-gradient(135deg, #7a1f39, #5d1329);
      box-shadow: 0 12px 24px rgba(122, 31, 57, 0.24);
      color: white;
      cursor: pointer;
      font: inherit;
      font-size: 2rem;
      line-height: 1;
      transition: transform 0.18s ease, box-shadow 0.18s ease;
    }
    .add-quiz:hover {
      transform: translateY(-2px);
      box-shadow: 0 16px 28px rgba(122, 31, 57, 0.3);
    }
    .add-quiz:focus-visible {
      outline: 3px solid #d9a89b;
      outline-offset: 3px;
    }
    .return-button {
      display: inline-flex;
      min-height: 44px;
      align-items: center;
      justify-content: center;
      margin-top: 24px;
      padding: 10px 16px;
      border: 1px solid rgba(122, 31, 57, 0.2);
      border-radius: 10px;
      background: rgba(255, 249, 246, 0.75);
      color: #2d1a1d;
      font-size: 0.9rem;
      font-weight: 700;
      text-decoration: none;
    }
    .return-button:hover { background: #fffaf7; }
    .return-button:focus-visible {
      outline: 3px solid #d9a89b;
      outline-offset: 3px;
    }
    .return-form .return-button {
      width: auto;
      min-height: 44px;
      margin-top: 24px;
      cursor: pointer;
    }
    .dashboard-actions {
      display: flex;
      flex-wrap: wrap;
      gap: 12px;
      margin-top: 22px;
    }
    .dashboard-actions .return-button {
      margin-top: 0;
      cursor: pointer;
    }
    @media (max-width: 600px) {
      .topbar { padding: 16px 18px; }
      .content { padding: 30px 18px 24px; }
      .quiz-card { padding: 20px; }
    }
    body { background: #303136; color: #eadbd6; }
    .dashboard { background: #9b2147; color: #eadbd6; }
    .topbar { border-color: rgba(234, 219, 214, 0.28); background: rgba(93, 19, 41, 0.3); }
    .subtitle, .count-label { color: #dec5c8; }
    .eyebrow { background: rgba(234, 219, 214, 0.14); color: #eadbd6; }
    .quiz-card { border-color: rgba(234, 219, 214, 0.26); background: linear-gradient(135deg, #75152f, #861a39); }
    .quiz-count { color: #eadbd6; }
    .return-button { border-color: rgba(234, 219, 214, 0.45); background: #414247; color: #eadbd6; }
    .return-button:hover { background: #505157; }
    .dashboard { width: min(1100px, 96vw); height: min(460px, calc(100dvh - 32px)); min-height: 0; }
    .content { display: grid; grid-template-columns: minmax(0, 1fr) minmax(280px, 0.9fr); grid-template-rows: auto auto auto 1fr auto; align-items: center; gap: 4px 18px; padding: 12px 24px; }
    .content > .eyebrow { grid-column: 1; grid-row: 1; margin: 0; }
    .content > h1 { grid-column: 1; grid-row: 2; }
    .content > .subtitle { grid-column: 1; grid-row: 3; margin: 8px 0; }
    .content > .quiz-card { grid-column: 2; grid-row: 1 / 5; min-height: 150px; padding: 16px; }
    .content > .dashboard-actions { grid-column: 1 / -1; grid-row: 5; margin-top: 4px; }
    .add-quiz { width: 48px; height: 48px; }
    @media (max-width: 720px) {
      .dashboard { width: min(96vw, 600px); height: auto; min-height: 0; }
      .content { display: flex; padding: 18px 20px; }
      .content > .quiz-card { min-height: 150px; }
    }
  </style>
</head>
<body>
  <main class="dashboard">
    <header class="topbar">
      <div class="brand">
        <span class="brand-mark" aria-hidden="true">E</span>
        <span>EXAMGUARD</span>
      </div>
      <span>Quiz library</span>
    </header>
    <section class="content">
      <span class="eyebrow">Your workspace</span>
      <h1>Welcome to EXAMGUARD</h1>
      <p class="subtitle">WELCOME_TEXT</p>
      <div class="quiz-card">
        <div>
          <p class="count-label">Number of quizzes</p>
          <p class="quiz-count">QUIZ_COUNT</p>
        </div>
        <form class="add-quiz-form" action="/quiz-maker" method="post">
          <input type="hidden" name="username" value="USERNAME_VALUE">
          <button class="add-quiz" type="submit" aria-label="Add quiz" title="Add quiz">+</button>
        </form>
      </div>
      <div class="dashboard-actions">
        <form action="/final-dashboard" method="post">
          <input type="hidden" name="username" value="USERNAME_VALUE">
          <button class="return-button" type="submit">Check out quizzes</button>
        </form>
        <a class="return-button" href="/login">Log-out</a>
      </div>
    </section>
  </main>
</body>
</html>
"""
    return (
        page.replace(b"WELCOME_TEXT", welcome_text.encode("utf-8"))
        .replace(b"USERNAME_VALUE", username_value.encode("utf-8"))
        .replace(b"QUIZ_COUNT", str(quiz_count).encode("ascii"))
    )


def render_final_dashboard(
    username: str,
    quizzes: list[dict[str, object]],
) -> bytes:
    """Render the save confirmation and expandable saved quiz list."""
    full_name = username.strip()
    quiz_buttons: list[str] = []
    quiz_panels: list[str] = []
    for index, quiz in enumerate(quizzes, start=1):
        quiz_id = quiz.get("quiz_id")
        quiz_type = quiz.get("quiz_type")
        quiz_data = quiz.get("quiz_data")
        if (
            not isinstance(quiz_id, int)
            or not isinstance(quiz_type, str)
            or not isinstance(quiz_data, list)
        ):
            raise RuntimeError("A saved quiz has invalid data.")

        details: list[str] = []
        for question in quiz_data:
            if not isinstance(question, dict):
                raise RuntimeError(f"Saved quiz {quiz_id} has invalid question data.")
            question_text = question.get("question")
            answer_text = question.get("answer")
            numbers = question.get("numbers")
            if (
                not isinstance(question_text, str)
                or not isinstance(numbers, list)
                or any(type(number) is not int for number in numbers)
            ):
                raise RuntimeError(f"Saved quiz {quiz_id} has invalid question data.")
            if isinstance(answer_text, str):
                answer_markup = escape(answer_text)
            elif (
                isinstance(answer_text, list)
                and len(numbers) > 1
                and 3 <= len(answer_text) <= 5
                and all(isinstance(answer, str) for answer in answer_text)
            ):
                answer_markup = (
                    '<ul class="answer-list">'
                    + "".join(
                        f"<li>{escape(answer)}</li>" for answer in answer_text
                    )
                    + "</ul><span class=\"answer-note\">Answers can be given in any order.</span>"
                )
            else:
                raise RuntimeError(f"Saved quiz {quiz_id} has invalid answer data.")
            number_label = ", ".join(str(number) for number in numbers)
            details.append(
                f"""<article class="question-card">
          <h3>Question {escape(number_label)}</h3>
          <p>{escape(question_text)}</p>
          <div class="answer"><strong>Answer{"" if isinstance(answer_text, str) else "s"}:</strong> {answer_markup}</div>
        </article>"""
            )

        quiz_buttons.append(
            f'<button class="quiz-button" type="button" aria-expanded="false" '
            f'aria-controls="quiz-panel-{index}" data-quiz-target="quiz-panel-{index}">'
            f"Quiz {index}</button>"
        )
        quiz_panels.append(
            f"""<section class="quiz-panel" id="quiz-panel-{index}" hidden>
        <h2>Quiz {index} · {escape(quiz_type.replace("_", " ").title())}</h2>
        <div class="question-grid">{''.join(details)}</div>
        <form action="/generate-pdf-link" method="post">
          <input type="hidden" name="username" value="{escape(full_name, quote=True)}">
          <input type="hidden" name="quiz_id" value="{quiz_id}">
          <button class="return-button" type="submit">Generate quiz link</button>
        </form>
      </section>"""
        )

    quiz_list_content = (
      f'<div class="quiz-view"><div class="quiz-buttons">{"".join(quiz_buttons)}</div>'
      f'{"".join(quiz_panels)}</div>'
        if quiz_buttons
        else '<p class="empty-state">No saved quizzes found.</p>'
    )
    page = f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>EXAMGUARD | Final Dashboard</title>
  <style>
    * {{ box-sizing: border-box; }}
    body {{
      min-height: 100vh;
      margin: 0;
      display: grid;
      place-items: center;
      padding: 32px 18px;
      background-color: #303136;
      background-image:
        radial-gradient(ellipse at 15% 12%, rgba(181, 46, 88, 0.08), transparent 32%),
        radial-gradient(ellipse at 88% 85%, rgba(217, 168, 155, 0.14), transparent 35%),
        repeating-linear-gradient(0deg, transparent 0 42px, rgba(122, 31, 57, 0.035) 43px, transparent 44px),
        repeating-linear-gradient(90deg, transparent 0 42px, rgba(122, 31, 57, 0.035) 43px, transparent 44px);
      color: #2d1a1d;
      font-family: "Segoe UI", Arial, sans-serif;
    }}
    .dashboard {{
      width: min(560px, 94vw);
      padding: 28px;
      border: 1px solid rgba(122, 31, 57, 0.18);
      border-radius: 24px;
      background: rgba(255, 249, 246, 0.92);
      box-shadow: 0 20px 50px rgba(45, 13, 24, 0.16);
    }}
    .eyebrow {{
      display: inline-block;
      margin-bottom: 14px;
      padding: 7px 12px;
      border-radius: 999px;
      background: rgba(122, 31, 57, 0.08);
      color: #7a1f39;
      font-size: 0.72rem;
      font-weight: 700;
      letter-spacing: 0.09em;
      text-transform: uppercase;
    }}
    h1 {{ margin: 0 0 24px; font-size: clamp(1.8rem, 4vw, 2.7rem); }}
    h2 {{ margin: 0 0 16px; font-size: 1.25rem; }}
    .quiz-buttons {{ display: flex; flex-direction: column; gap: 10px; }}
    .quiz-button, .return-button {{
      width: 100%;
      min-height: 44px;
      padding: 10px 16px;
      border: 1px solid rgba(122, 31, 57, 0.18);
      border-radius: 10px;
      background: #fffaf7;
      color: #2d1a1d;
      cursor: pointer;
      font: inherit;
      font-weight: 700;
      text-decoration: none;
    }}
    .quiz-button {{ text-align: left; }}
    .quiz-button[aria-expanded="true"] {{
      border-color: #7a1f39;
      background: #f3e1df;
      color: #5d1329;
    }}
    .quiz-panel {{
      margin-top: 18px;
      padding: 18px;
      border: 1px solid rgba(122, 31, 57, 0.18);
      border-radius: 14px;
      background: #f8f1ee;
    }}
    .question-card {{
      margin-top: 12px;
      padding: 14px;
      border-radius: 10px;
      background: #fffaf7;
    }}
    .question-card h3 {{ margin: 0 0 8px; font-size: 0.95rem; }}
    .question-card p {{ margin: 7px 0; line-height: 1.5; overflow-wrap: anywhere; }}
    .answer {{ color: #5b7256; }}
    .answer-list {{ margin: 8px 0; padding-left: 22px; }}
    .answer-list li {{ margin: 4px 0; }}
    .answer-note {{ font-size: 0.85rem; }}
    .empty-state {{ color: #6b4f54; }}
    .dashboard-actions {{ display: flex; flex-direction: column; gap: 12px; margin-top: 24px; }}
    .dashboard-actions form {{ width: 100%; }}
    .return-button {{ display: inline-flex; align-items: center; margin-top: 0; }}
    [hidden] {{ display: none !important; }}
    @media (max-width: 600px) {{ .dashboard {{ padding: 22px 18px; }} }}
    body {{ background: #303136; color: #eadbd6; }}
    .dashboard {{ border-color: rgba(122, 31, 57, 0.3); background: #9b2147; color: #eadbd6; }}
    .eyebrow {{ background: rgba(234, 219, 214, 0.14); color: #eadbd6; }}
    .quiz-button, .return-button {{ border-color: rgba(234, 219, 214, 0.32); background: linear-gradient(135deg, #b52e58, #861a39); color: #eadbd6; }}
    .quiz-button[aria-expanded="true"] {{ border-color: #f0bdc6; background: #75152f; color: #eadbd6; }}
    .quiz-panel {{ border-color: rgba(234, 219, 214, 0.28); background: #75152f; }}
    .question-card {{ background: #a92a50; color: #eadbd6; }}
    .answer {{ color: #e2edcf; }}
    .empty-state {{ color: #dec5c8; }}
    .return-button:hover {{ background: #861a39; }}
    .dashboard {{ width: min(1020px, 96vw); padding: 16px; }}
    .quiz-view {{ display: grid; grid-template-columns: minmax(100px, 0.24fr) minmax(0, 0.76fr); align-items: start; gap: 12px; }}
    .quiz-buttons {{ display: flex; flex-direction: column; flex-wrap: nowrap; gap: 6px; max-height: min(58vh, 480px); overflow-y: auto; overflow-x: hidden; }}
    .quiz-button {{ flex: 0 0 auto; width: 100%; min-height: 30px; padding: 4px 8px; font-size: 0.82rem; }}
    .quiz-panel {{ grid-column: 2; min-width: 0; margin-top: 0; }}
    .quiz-panel {{ display: flex; flex-direction: column; gap: 6px; max-height: none; overflow: visible; padding: 8px; }}
    .question-grid {{ display: grid; height: auto; grid-template-rows: auto; grid-auto-flow: column; grid-auto-columns: minmax(240px, 1fr); gap: 6px; overflow-x: auto; overflow-y: visible; }}
    .question-card {{ margin-top: 0; padding: 8px; }}
    .dashboard-actions {{ flex-direction: row; gap: 10px; margin-top: 14px; }}
    .dashboard-actions form {{ flex: 1; }}
    @media (max-width: 720px) {{
      .dashboard {{ padding: 14px; }}
      .quiz-view {{ grid-template-columns: 1fr; }}
      .quiz-buttons {{ flex-direction: row; max-height: none; overflow-x: auto; overflow-y: hidden; }}
      .quiz-button {{ flex: 0 0 96px; width: auto; }}
      .quiz-panel {{ grid-column: 1; }}
      .question-grid {{ height: auto; grid-auto-columns: minmax(220px, 82vw); }}
      .dashboard-actions {{ flex-direction: column; }}
    }}
  </style>
</head>
<body>
  <main class="dashboard">
    <span class="eyebrow">Final Dashboard</span>
    <h1>The Quiz is Saved</h1>
    <h2>Your saved quizzes</h2>
    {quiz_list_content}
    <div class="dashboard-actions">
      <form action="/home" method="post">
        <input type="hidden" name="username" value="{escape(full_name, quote=True)}">
        <button class="return-button" type="submit">Return to quiz library</button>
      </form>
      <form action="/home" method="post">
        <input type="hidden" name="username" value="{escape(full_name, quote=True)}">
        <button class="return-button" type="submit">Menu</button>
      </form>
    </div>
  </main>
  <script>
    document.querySelectorAll(".quiz-button").forEach((button) => {{
      button.addEventListener("click", () => {{
        const selectedPanel = document.getElementById(button.dataset.quizTarget);
        const shouldOpen = selectedPanel.hidden;
        document.querySelectorAll(".quiz-panel").forEach((panel) => {{
          panel.hidden = true;
        }});
        document.querySelectorAll(".quiz-button").forEach((quizButton) => {{
          quizButton.setAttribute("aria-expanded", "false");
        }});
        selectedPanel.hidden = !shouldOpen;
        button.setAttribute("aria-expanded", String(shouldOpen));
      }});
    }});
  </script>
</body>
</html>
"""
    return page.encode("utf-8")


def render_public_quiz(quiz: dict[str, object]) -> bytes:
    """Render a standalone quiz webpage without revealing its answers."""
    quiz_id = quiz.get("quiz_id")
    quiz_type = quiz.get("quiz_type")
    quiz_data = quiz.get("quiz_data")
    if (
        not isinstance(quiz_id, int)
        or not isinstance(quiz_type, str)
        or not isinstance(quiz_data, list)
    ):
        raise RuntimeError("The saved quiz has invalid data.")

    question_cards: list[str] = []
    for question in quiz_data:
        if not isinstance(question, dict):
            raise RuntimeError(f"Saved quiz {quiz_id} has invalid question data.")
        question_text = question.get("question")
        numbers = question.get("numbers")
        if (
            not isinstance(question_text, str)
            or not isinstance(numbers, list)
            or any(type(number) is not int for number in numbers)
        ):
            raise RuntimeError(f"Saved quiz {quiz_id} has invalid question data.")
        number_label = ", ".join(str(number) for number in numbers)
        question_cards.append(
            f'<article><h2>Question {escape(number_label)}</h2>'
            f'<p>{escape(question_text)}</p></article>'
        )

    page = f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>EXAMGUARD | Welcome to the quiz</title>
  <style>
    * {{ box-sizing: border-box; }}
    body {{ min-height: 100vh; margin: 0; padding: 32px 18px; background: #303136; color: #eadbd6; font-family: "Segoe UI", Arial, sans-serif; }}
    main {{ width: min(700px, 94vw); margin: 4vh auto; padding: 28px; border-radius: 20px; background: #fffaf7; }}
    h1 {{ margin-top: 0; }}
    article {{ margin-top: 14px; padding: 16px; border-radius: 12px; background: #f8f1ee; }}
    article h2 {{ margin: 0 0 8px; font-size: 1rem; }}
    article p {{ margin: 0; line-height: 1.5; overflow-wrap: anywhere; }}
    body {{ background: #303136; color: #eadbd6; }}
    main {{ background: #9b2147; color: #eadbd6; }}
    article {{ background: #75152f; color: #eadbd6; }}
    main {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(260px, 1fr)); gap: 12px; }}
    main > h1, main > p {{ grid-column: 1 / -1; }}
    main > .question-grid {{ grid-column: 1 / -1; }}
    .question-grid {{ display: grid; height: 150px; grid-template-rows: minmax(0, 1fr); grid-auto-flow: column; grid-auto-columns: minmax(240px, 1fr); gap: 8px; overflow-x: auto; overflow-y: hidden; }}
    @media (max-width: 720px) {{ .question-grid {{ height: 140px; grid-auto-columns: minmax(220px, 82vw); }} }}
  </style>
</head>
<body>
  <main>
    <h1>Welcome to the quiz</h1>
    <p>{escape(quiz_type.replace("_", " ").title())}</p>
    <div class="question-grid">{''.join(question_cards)}</div>
  </main>
</body>
</html>
"""
    return page.encode("utf-8")


def render_quiz_pdf(quiz: dict[str, object]) -> bytes:
    """Render a printable quiz PDF containing questions but not answers."""
    quiz_id = quiz.get("quiz_id")
    quiz_type = quiz.get("quiz_type")
    quiz_data = quiz.get("quiz_data")
    if (
        not isinstance(quiz_id, int)
        or not isinstance(quiz_type, str)
        or not isinstance(quiz_data, list)
    ):
        raise RuntimeError("The saved quiz has invalid data.")

    fonts_dir = os.path.join(os.path.dirname(reportlab.__file__), "fonts")
    pdfmetrics.registerFont(
        TTFont("ExamGuardVera", os.path.join(fonts_dir, "Vera.ttf"))
    )
    pdfmetrics.registerFont(
        TTFont("ExamGuardVera-Bold", os.path.join(fonts_dir, "VeraBd.ttf"))
    )
    pdfmetrics.registerFontFamily(
        "ExamGuardVera",
        normal="ExamGuardVera",
        bold="ExamGuardVera-Bold",
    )
    styles = getSampleStyleSheet()
    title_style = ParagraphStyle(
        "QuizTitle",
        parent=styles["Title"],
        fontName="ExamGuardVera-Bold",
        alignment=TA_CENTER,
        textColor=colors.HexColor("#5d1329"),
        spaceAfter=8,
    )
    subtitle_style = ParagraphStyle(
        "QuizSubtitle",
        parent=styles["Normal"],
        fontName="ExamGuardVera",
        alignment=TA_CENTER,
        textColor=colors.HexColor("#6b4f54"),
        spaceAfter=22,
    )
    question_style = ParagraphStyle(
        "QuizQuestion",
        parent=styles["Normal"],
        fontName="ExamGuardVera",
        fontSize=11,
        leading=16,
        spaceAfter=18,
    )
    document_buffer = BytesIO()
    document = SimpleDocTemplate(
        document_buffer,
        pagesize=letter,
        rightMargin=0.75 * inch,
        leftMargin=0.75 * inch,
        topMargin=0.7 * inch,
        bottomMargin=0.7 * inch,
        title="ExamGuard Quiz",
    )
    story = [
        Paragraph("Welcome to the quiz", title_style),
        Paragraph(escape(quiz_type.replace("_", " ").title()), subtitle_style),
    ]
    for question in quiz_data:
        if not isinstance(question, dict):
            raise RuntimeError(f"Saved quiz {quiz_id} has invalid question data.")
        question_text = question.get("question")
        numbers = question.get("numbers")
        if (
            not isinstance(question_text, str)
            or not isinstance(numbers, list)
            or any(type(number) is not int for number in numbers)
        ):
            raise RuntimeError(f"Saved quiz {quiz_id} has invalid question data.")
        number_label = ", ".join(str(number) for number in numbers)
        story.append(
            Paragraph(
                f"<b>Question {escape(number_label)}</b><br/>{escape(question_text)}",
                question_style,
            )
        )
    document.build(story)
    return document_buffer.getvalue()


def render_pdf_link_page(link: str) -> bytes:
    """Render a page with a clickable and copyable link to the quiz PDF."""
    escaped_link = escape(link, quote=True)
    page = f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>EXAMGUARD | Quiz PDF link</title>
  <style>
    body {{ margin: 0; padding: 32px 18px; background: #303136; color: #eadbd6; font-family: "Segoe UI", Arial, sans-serif; }}
    main {{ width: min(560px, 94vw); margin: 10vh auto; padding: 28px; border-radius: 20px; background: #fffaf7; }}
    h1 {{ margin-top: 0; }}
    .link-field {{ display: flex; gap: 8px; }}
    input {{ min-width: 0; flex: 1; padding: 12px; border: 1px solid rgba(122, 31, 57, 0.18); border-radius: 8px; font: inherit; }}
    button, a {{ display: inline-block; padding: 12px 16px; border: 0; border-radius: 10px; background: #7a1f39; color: #fff; font: inherit; font-weight: 700; text-decoration: none; cursor: pointer; }}
    a:focus-visible, button:focus-visible {{ outline: 3px solid #d9a89b; outline-offset: 3px; }}
    body {{ background: #303136; color: #eadbd6; }}
    main {{ background: #9b2147; color: #eadbd6; }}
    main {{ width: min(960px, 96vw); }}
    input {{ background: #414247; color: #eadbd6; }}
    button, a {{ background: #b52e58; }}
    button:hover, a:hover {{ background: #861a39; }}
  </style>
</head>
<body>
  <main>
    <h1>Quiz link generated</h1>
    <p>Copy this URL to share the PDF, or open it now:</p>
    <div class="link-field">
      <input id="quiz-link" aria-label="Shareable quiz PDF link" readonly value="{escaped_link}">
      <button id="copy-link" type="button">Copy link</button>
    </div>
    <p id="copy-status" role="status"></p>
    <p><a href="{escaped_link}">Open quiz PDF</a></p>
  </main>
  <script>
    const linkField = document.getElementById("quiz-link");
    const copyStatus = document.getElementById("copy-status");
    document.getElementById("copy-link").addEventListener("click", async () => {{
      try {{
        await navigator.clipboard.writeText(linkField.value);
        copyStatus.textContent = "Link copied.";
      }} catch {{
        linkField.select();
        copyStatus.textContent = "Copy failed. The link is selected; copy it manually.";
      }}
    }});
  </script>
</body>
</html>
"""
    return page.encode("utf-8")


def render_page(
    mode: str = "login",
    message: str = "",
    success: bool = False,
) -> bytes:
    """Render a sign-in or registration page."""
    is_register = mode == "register"
    title = "Create your ExamGuard account" if is_register else "Welcome to ExamGuard"
    subtitle = (
        "Register to access your protected examination workspace."
        if is_register
        else "Sign in securely to continue to your protected examination workspace."
    )
    username_autocomplete = "username"
    feedback = ""
    if message:
        feedback_class = "feedback success" if success else "feedback error"
        feedback = (
            f'<p class="{feedback_class}" role="status">{escape(message)}</p>'
        )

    if is_register:
        password_fields = """
      <label for="password">Password</label>
      <input id="password" name="password" type="password" autocomplete="new-password"
             minlength="8" maxlength="1024" required>
      <label for="confirm-password">Confirm password</label>
      <input id="confirm-password" name="confirm_password" type="password"
             autocomplete="new-password" minlength="8" maxlength="1024" required>
"""
        submit_text = "Create account"
        alternate_link = '<a href="/login">Already registered? Sign in</a>'
        form_action = "/register"
    else:
        password_fields = """
      <label for="password">Password</label>
      <input id="password" name="password" type="password"
             autocomplete="current-password" maxlength="1024" required>
"""
        submit_text = "Sign in"
        alternate_link = '<a href="/register">New here? Create an account</a>'
        form_action = "/login"

    page = f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <meta name="theme-color" content="#303136">
  <title>ExamGuard | {"Register" if is_register else "Sign in"}</title>
  <style>
    :root {{
      --primary: #b52e58;
      --primary-dark: #75152f;
      --accent: #f0bdc6;
      --surface: #414247;
      --text: #2d1a1d;
      --muted: #6b4f54;
    }}
    * {{ box-sizing: border-box; }}
    body {{
      min-height: 100vh; margin: 0; display: grid; place-items: center;
      padding: 24px;
      background-color: #303136;
      background-image:
        radial-gradient(ellipse at 15% 12%, rgba(181, 46, 88, 0.08), transparent 32%),
        radial-gradient(ellipse at 88% 85%, rgba(217, 168, 155, 0.14), transparent 35%),
        repeating-linear-gradient(0deg, transparent 0 42px, rgba(122, 31, 57, 0.035) 43px, transparent 44px),
        repeating-linear-gradient(90deg, transparent 0 42px, rgba(122, 31, 57, 0.035) 43px, transparent 44px);
      color: #2d1a1d;
      font-family: "Segoe UI", Arial, sans-serif;
    }}
    .card {{
      width: min(100%, 480px); padding: 38px; border: 1px solid rgba(122, 31, 57, 0.18);
      border-radius: 16px; background: #fffaf7;
      box-shadow: 0 18px 55px rgba(45, 13, 24, 0.09);
    }}
    .brand {{ display: flex; align-items: center; gap: 12px; margin-bottom: 32px; }}
    .brand-mark {{
      display: grid; width: 42px; height: 42px; place-items: center;
      border-radius: 11px; background: #7a1f39; color: #fff;
      font-size: 22px; font-weight: 700;
    }}
    .brand-name {{ font-size: 19px; font-weight: 700; }}
    h1 {{ margin: 0; font-size: clamp(25px, 6vw, 30px); letter-spacing: -0.6px; }}
    .subtitle {{ margin: 10px 0 28px; color: #6b4f54; line-height: 1.6; }}
    label {{ display: block; margin: 0 0 8px; color: #2d1a1d; font-size: 14px; font-weight: 650; }}
    input {{
      width: 100%; min-height: 48px; margin-bottom: 19px; padding: 11px 13px;
      border: 1px solid rgba(122, 31, 57, 0.18); border-radius: 8px; background: #fffaf7;
      color: #2d1a1d; font: inherit;
    }}
    input:focus {{ border-color: #7a1f39; outline: 3px solid rgb(122 31 57 / 15%); }}
    button {{
      width: 100%; min-height: 49px; border: 0; border-radius: 8px;
      background: #7a1f39; color: white; cursor: pointer; font: inherit;
      font-weight: 700;
    }}
    button:hover {{ background: #5d1329; }}
    .feedback {{ margin: 16px 0 0; font-size: 14px; line-height: 1.5; }}
    .error {{ color: #a63838; }}
    .success {{ color: #617b59; }}
    .alternate {{ margin: 20px 0 0; text-align: center; font-size: 14px; }}
    a {{ color: #7a1f39; font-weight: 600; }}
    .status {{ margin: 24px 0 0; color: #6b4f54; text-align: center; font-size: 12px; }}
    .return {{ margin: 18px 0 0; text-align: center; }}
    .return-button {{
      display: inline-block;
      padding: 10px 16px;
      border: 1px solid rgba(122, 31, 57, 0.18);
      border-radius: 8px;
      background: #fffaf7;
      color: #2d1a1d;
      font-size: 14px;
      font-weight: 650;
      text-decoration: none;
    }}
    .return-button:hover {{ background: #505157; }}
    .return-button:focus-visible {{ outline: 3px solid rgba(122, 31, 57, 0.25); }}
    @media (max-width: 480px) {{ .card {{ padding: 28px 22px; }} }}
    body {{ background: #303136; color: #eadbd6; }}
    .card {{ border-color: rgba(122, 31, 57, 0.3); background: #9b2147; color: #eadbd6; }}
    .brand-mark {{ background: #b52e58; }}
    .subtitle, .status {{ color: #dec5c8; }}
    label {{ color: #eadbd6; }}
    input {{ border-color: rgba(234, 219, 214, 0.24); background: #414247; color: #eadbd6; }}
    input:focus {{ border-color: #ef7595; outline-color: rgba(255, 248, 244, 0.35); }}
    button {{ background: #b52e58; }}
    button:hover {{ background: #861a39; }}
    .success {{ color: #e2edcf; }}
    a {{ color: #ffd5df; }}
    .return-button {{ border-color: rgba(234, 219, 214, 0.45); background: #414247; color: #eadbd6; }}
    .return-button:hover {{ background: #505157; }}
    .card {{ width: min(960px, 96vw); min-height: 420px; display: grid; grid-template-columns: minmax(0, 0.9fr) minmax(0, 1.1fr); align-content: center; gap: 0 24px; padding: 26px 34px; }}
    .brand {{ grid-column: 1; margin-bottom: 10px; }}
    h1, .subtitle, .status {{ grid-column: 1; }}
    main.card > form {{ grid-column: 2; grid-row: 1 / span 4; align-self: center; }}
    .feedback, .alternate, .return {{ grid-column: 1 / -1; }}
    @media (max-width: 720px) {{ .card {{ width: min(100%, 480px); min-height: 0; display: block; padding: 28px 22px; }} }}
  </style>
</head>
<body>
  <main class="card">
    <div class="brand">
      <span class="brand-mark" aria-hidden="true">E</span>
      <span class="brand-name">ExamGuard</span>
    </div>
    <h1>{escape(title)}</h1>
    <p class="subtitle">{escape(subtitle)}</p>
    <form action="{form_action}" method="post">
      <label for="username">Username</label>
      <input id="username" name="username" autocomplete="{username_autocomplete}"
             maxlength="255" required>
{password_fields}      <button type="submit">{submit_text}</button>
    </form>
    {feedback}
    <p class="alternate">{alternate_link}</p>
    {f'<p class="return"><a class="return-button" href="/login">Return to sign in</a></p>' if is_register else ""}
    <p class="status">Secure access · Protected student workspace</p>
  </main>
</body>
</html>
"""
    return page.encode("utf-8")


class ExamGuardRequestHandler(BaseHTTPRequestHandler):
    """Serve account pages and handle login and registration forms."""

    def do_GET(self) -> None:
        path = urlsplit(self.path).path
        if path in ("/", "/login"):
            self._send_page(render_page())
        elif path == "/register":
            self._send_page(render_page("register"))
        elif path == "/home":
            self._send_page(render_quiz_dashboard())
        elif path == "/quiz-maker":
            self._send_page(render_blank_page())
        elif path.startswith("/quiz-pdf/"):
            quiz_id_text = path[len("/quiz-pdf/") :]
            if (
                not quiz_id_text.isascii()
                or not quiz_id_text.isdigit()
                or len(quiz_id_text) > 20
                or int(quiz_id_text) < 1
            ):
                self._send_page(b"Not found", status=404, content_type="text/plain")
                return
            quiz_id = int(quiz_id_text)
            try:
                quiz = get_saved_quiz(quiz_id)
                if quiz is None:
                    self._send_page(
                        b"Quiz not found",
                        status=404,
                        content_type="text/plain",
                    )
                    return
                pdf = render_quiz_pdf(quiz)
            except (mysql.connector.Error, RuntimeError) as error:
                print(f"Quiz database error: {error}")
                self._send_page(
                    b"The quiz PDF could not be loaded. Check the quiz database.",
                    status=503,
                    content_type="text/plain",
                )
                return
            self._send_page(
                pdf,
                content_type="application/pdf",
                content_disposition=f'inline; filename="examguard-quiz-{quiz_id}.pdf"',
            )
        elif path.startswith("/quiz/"):
            quiz_id_text = path[len("/quiz/") :]
            if (
                not quiz_id_text.isascii()
                or not quiz_id_text.isdigit()
                or len(quiz_id_text) > 20
                or int(quiz_id_text) < 1
            ):
                self._send_page(b"Not found", status=404, content_type="text/plain")
                return
            try:
                quiz = get_saved_quiz(int(quiz_id_text))
                if quiz is None:
                    self._send_page(
                        b"Quiz not found",
                        status=404,
                        content_type="text/plain",
                    )
                    return
                page = render_public_quiz(quiz)
            except (mysql.connector.Error, RuntimeError) as error:
                print(f"Quiz database error: {error}")
                self._send_page(
                    b"The quiz could not be loaded. Check the quiz database.",
                    status=503,
                    content_type="text/plain",
                )
                return
            self._send_page(page)
        else:
            self._send_page(b"Not found", status=404, content_type="text/plain")

    def do_POST(self) -> None:
        path = urlsplit(self.path).path
        if path not in (
            "/login",
            "/register",
            "/quiz-maker",
            "/home",
            "/build-quiz",
            "/save-quiz",
            "/final-dashboard",
            "/generate-pdf-link",
        ):
            self._send_page(b"Not found", status=404, content_type="text/plain")
            return

        content_length = self.headers.get("Content-Length", "")
        max_form_bytes = (
            MAX_QUIZ_FORM_BYTES if path == "/save-quiz" else MAX_FORM_BYTES
        )
        if not content_length.isdigit() or int(content_length) > max_form_bytes:
            if path == "/save-quiz":
                self._send_page(
                    b'{"error":"Quiz submission is too large."}',
                    status=400,
                    content_type="application/json; charset=utf-8",
                )
                return
            self._send_page(b"Invalid form submission", status=400, content_type="text/plain")
            return

        raw_form = self.rfile.read(int(content_length))
        try:
            form_data = parse_qs(
                raw_form.decode("utf-8"),
                keep_blank_values=True,
                max_num_fields=100,
            )
        except (UnicodeDecodeError, ValueError):
            self._send_page(b"Invalid form submission", status=400, content_type="text/plain")
            return

        username = form_data.get("username", [""])[0].strip()
        if path == "/generate-pdf-link":
            quiz_id_text = form_data.get("quiz_id", [""])[0]
            if (
                not username
                or len(username) > 255
                or not quiz_id_text.isascii()
                or not quiz_id_text.isdigit()
                or len(quiz_id_text) > 20
                or int(quiz_id_text) < 1
            ):
                self._send_page(
                    b"Invalid form submission",
                    status=400,
                    content_type="text/plain",
                )
                return
            quiz_id = int(quiz_id_text)
            try:
                quizzes = get_saved_quizzes(username)
                quiz = next(
                    (item for item in quizzes if item.get("quiz_id") == quiz_id),
                    None,
                )
                if quiz is None:
                    self._send_page(
                        b"Quiz not found",
                        status=404,
                        content_type="text/plain",
                    )
                    return
                link = quiz_pdf_url(quiz_id, self.server.server_address)
            except (mysql.connector.Error, RuntimeError) as error:
                print(f"Quiz database error: {error}")
                self._send_page(
                    b"The quiz PDF link could not be generated. Check the quiz database.",
                    status=503,
                    content_type="text/plain",
                )
                return
            self._send_page(render_pdf_link_page(link))
            return

        if path == "/final-dashboard":
            if not username or len(username) > 255:
                self._send_page(
                    b"Invalid form submission",
                    status=400,
                    content_type="text/plain",
                )
                return
            try:
                quizzes = get_saved_quizzes(username)
                page = render_final_dashboard(username, quizzes)
            except (mysql.connector.Error, RuntimeError) as error:
                print(f"Quiz database error: {error}")
                self._send_page(
                    b"The saved quizzes could not be loaded. Check the quiz database.",
                    status=503,
                    content_type="text/plain",
                )
                return
            self._send_page(page)
            return

        if path == "/save-quiz":
            quiz_type = form_data.get("quiz_type", [""])[0]
            quiz_data = validate_quiz_data(
                quiz_type,
                form_data.get("quiz_data", [""])[0],
            )
            if not username or len(username) > 255 or quiz_data is None:
                self._send_page(
                    json.dumps(
                        {"error": "Enter every question and answer before saving."}
                    ).encode("utf-8"),
                    status=400,
                    content_type="application/json; charset=utf-8",
                )
                return
            try:
                save_quiz(username, quiz_type, quiz_data)
            except (mysql.connector.Error, RuntimeError) as error:
                print(f"Quiz database error: {error}")
                self._send_page(
                    json.dumps(
                        {
                            "error": (
                                "The quiz could not be saved. Check the quiz database "
                                "and try again."
                            )
                        }
                    ).encode("utf-8"),
                    status=503,
                    content_type="application/json; charset=utf-8",
                )
                return
            self._send_page(
                b'{"message":"Quiz saved."}',
                status=201,
                content_type="application/json; charset=utf-8",
            )
            return

        if path == "/home":
            if len(username) > 255:
                self._send_page(
                    b"Invalid form submission",
                    status=400,
                    content_type="text/plain",
                )
                return
            try:
                quiz_count = count_quizzes(username)
            except (mysql.connector.Error, RuntimeError) as error:
                print(f"Quiz database error: {error}")
                self._send_page(
                    b"The quiz library is unavailable. Check the quiz database.",
                    status=503,
                    content_type="text/plain",
                )
                return
            self._send_page(render_quiz_dashboard(username, quiz_count))
            return

        if path == "/build-quiz":
            quiz_type = form_data.get("quiz_type", [""])[0]
            item_count_value = form_data.get("item_count", [""])[0]
            item_count = parse_item_count(item_count_value)
            if (
                len(username) > 255
                or quiz_type not in ("true_false", "identification")
                or item_count is None
            ):
                self._send_page(
                    b"Choose a quiz type and enter between 1 and 30 items.",
                    status=400,
                    content_type="text/plain",
                )
                return
            self._send_page(
                render_quiz_builder(username, quiz_type, item_count)
            )
            return

        if path == "/quiz-maker":
            if len(username) > 255:
                self._send_page(
                    b"Invalid form submission",
                    status=400,
                    content_type="text/plain",
                )
                return
            item_count_value = form_data.get("item_count", [""])[0]
            item_count = parse_item_count(item_count_value)
            self._send_page(render_blank_page(username, item_count))
            return

        password = form_data.get("password", [""])[0]
        if not username or not password or len(username) > 255 or len(password) > 1024:
            self._send_page(
                render_page(
                    "register" if path == "/register" else "login",
                    "Enter a valid username and password.",
                ),
                status=400,
            )
            return

        is_register = path == "/register"
        if is_register:
            confirmation = form_data.get("confirm_password", [""])[0]
            if len(password) < 8:
                self._send_page(
                    render_page("register", "Password must be at least 8 characters."),
                    status=400,
                )
                return
            if password != confirmation:
                self._send_page(
                    render_page("register", "The passwords do not match."),
                    status=400,
                )
                return

        try:
            if is_register:
                created = register_user(username, password)
                message = (
                    "Account created. You can now sign in."
                    if created
                  else "That username is already registered."
                )
                success = created
            else:
                success = authenticate_user(username, password)
                message = (
                    "Sign-in successful."
                    if success
                    else "The username or password is incorrect."
                )
        except (mysql.connector.Error, RuntimeError) as error:
            print(f"Account database error: {error}")
            self._send_page(
                render_page(
                    "register" if is_register else "login",
                    "The account database is unavailable. Check the MySQL settings.",
                ),
                status=503,
            )
            return

        if success and not is_register:
            try:
                quiz_count = count_quizzes(username)
            except (mysql.connector.Error, RuntimeError) as error:
                print(f"Quiz database error: {error}")
                self._send_page(
                    render_page(
                        "login",
                        "The quiz library is unavailable. Check the quiz database.",
                    ),
                    status=503,
                )
                return
            self._send_page(
                render_quiz_dashboard(username, quiz_count),
                status=200,
            )
            return

        self._send_page(
            render_page("register" if is_register else "login", message, success),
            status=200 if success else 400,
        )

    def _send_page(
        self,
        body: bytes,
        status: int = 200,
        content_type: str = "text/html; charset=utf-8",
        content_disposition: str | None = None,
    ) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        if content_disposition is not None:
            self.send_header("Content-Disposition", content_disposition)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args: object) -> None:
        print(f"{self.address_string()} - {format % args}")
