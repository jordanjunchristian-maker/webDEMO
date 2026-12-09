import json
import os
import unittest
from http.server import ThreadingHTTPServer
from threading import Thread
from unittest.mock import MagicMock, patch
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

import main
from database import hash_password, verify_password
from login import ExamGuardRequestHandler


class ExamGuardAccountTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), ExamGuardRequestHandler)
        cls.server_thread = Thread(target=cls.server.serve_forever, daemon=True)
        cls.server_thread.start()
        cls.base_url = f"http://127.0.0.1:{cls.server.server_port}"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.server_thread.join()

    def post(self, path, values):
        request = Request(
            f"{self.base_url}{path}",
            data=urlencode(values).encode(),
            headers={"Content-Type": "application/x-www-form-urlencoded"},
            method="POST",
        )
        try:
            return urlopen(request)
        except HTTPError as error:
            return error

    def test_password_hash_is_salted_and_verifies_without_storing_plaintext(self):
        first_hash = hash_password("a-long-password")
        second_hash = hash_password("a-long-password")

        self.assertNotEqual(first_hash, second_hash)
        self.assertNotIn("a-long-password", first_hash)
        self.assertTrue(verify_password("a-long-password", first_hash))
        self.assertFalse(verify_password("incorrect", first_hash))
        self.assertFalse(verify_password("a-long-password", "plain-text-password"))

    def test_homepage_links_to_registration(self):
        with urlopen(self.base_url) as response:
            page = response.read().decode("utf-8")

        self.assertEqual(response.status, 200)
        self.assertIn("<title>ExamGuard | Sign in</title>", page)
        self.assertIn(
            "grid-template-columns: minmax(0, 0.9fr) minmax(0, 1.1fr)",
            page,
        )
        self.assertIn('action="/login" method="post"', page)
        self.assertIn('href="/register"', page)
        self.assertNotIn('class="return-button"', page)
        self.assertIn("body { background: #303136", page)
        self.assertIn("--primary: #b52e58", page)
        self.assertIn("repeating-linear-gradient", page)

    def test_registration_page_has_confirm_password_field(self):
        with urlopen(f"{self.base_url}/register") as response:
            page = response.read().decode("utf-8")

        self.assertEqual(response.status, 200)
        self.assertIn("<title>ExamGuard | Register</title>", page)
        self.assertIn('action="/register" method="post"', page)
        self.assertIn('name="confirm_password"', page)
        self.assertIn('class="return-button" href="/login"', page)

    def test_register_post_creates_account(self):
        with patch("login.register_user", return_value=True) as register:
            response = self.post(
                "/register",
                {
                    "username": "student",
                    "password": "a-long-password",
                    "confirm_password": "a-long-password",
                },
            )
            with response:
                page = response.read().decode("utf-8")

        self.assertEqual(response.status, 200)
        self.assertIn("Account created. You can now sign in.", page)
        register.assert_called_once_with("student", "a-long-password")

    def test_registration_rejects_duplicate_username(self):
        with patch("login.register_user", return_value=False):
            response = self.post(
                "/register",
                {
                    "username": "student",
                    "password": "a-long-password",
                    "confirm_password": "a-long-password",
                },
            )
            with response:
                page = response.read().decode("utf-8")

        self.assertEqual(response.status, 400)
        self.assertIn("That username is already registered.", page)

    def test_registration_rejects_mismatched_passwords(self):
        with patch("login.register_user") as register:
            response = self.post(
                "/register",
                {
                    "username": "student",
                    "password": "a-long-password",
                    "confirm_password": "a-different-password",
                },
            )
            with response:
                page = response.read().decode("utf-8")

        self.assertEqual(response.status, 400)
        self.assertIn("The passwords do not match.", page)
        register.assert_not_called()

    def test_login_checks_credentials_against_account_store(self):
        with (
            patch("login.authenticate_user", return_value=True) as authenticate,
            patch("login.count_quizzes", return_value=2) as count_quizzes,
        ):
            response = self.post(
                "/login",
                {"username": "student", "password": "a-long-password"},
            )
            with response:
                page = response.read().decode("utf-8")

        self.assertEqual(response.status, 200)
        self.assertIn("Welcome to EXAMGUARD", page)
        self.assertIn("width: min(1100px, 96vw); height: min(460px", page)
        self.assertIn("Professor student", page)
        self.assertIn("Number of quizzes", page)
        self.assertIn('<p class="quiz-count">2</p>', page)
        count_quizzes.assert_called_once_with("student")
        self.assertIn("Check out quizzes", page)
        self.assertIn('action="/final-dashboard" method="post"', page)
        self.assertIn('aria-label="Add quiz"', page)
        self.assertIn('action="/quiz-maker" method="post"', page)
        self.assertNotIn("Welcome to the Quiz-Making station!", page)
        self.assertIn("width: min(600px, 92vw)", page)
        self.assertIn("repeating-linear-gradient", page)
        self.assertIn("flex-direction: column", page)
        self.assertIn('<a class="return-button" href="/login">Log-out</a>', page)

        station_response = self.post("/quiz-maker", {"username": "student"})
        with station_response:
            station_page = station_response.read().decode("utf-8")
        self.assertEqual(station_response.status, 200)
        self.assertIn("Welcome to the Quiz-Making station!", station_page)
        self.assertIn("Professor student", station_page)
        self.assertIn("True or False", station_page)
        self.assertIn("Identification", station_page)
        self.assertIn(
            'name="item_count" type="number" min="1" max="30" step="1"',
            station_page,
        )
        self.assertIn('label for="item-count">Number of items</label>', station_page)
        self.assertIn('itemCount.value = "30"', station_page)
        self.assertIn("width: min(600px, 92vw)", station_page)
        self.assertIn("width: min(900px, 94vw); min-height: 0; height: auto", station_page)
        self.assertIn("repeating-linear-gradient", station_page)
        self.assertIn("min-height: 92px", station_page)
        self.assertIn('action="/build-quiz" method="post"', station_page)
        self.assertIn('name="quiz_type" value="true_false"', station_page)
        self.assertIn('name="quiz_type" value="identification"', station_page)
        self.assertIn('action="/home" method="post"', station_page)

        station_with_count = self.post(
            "/quiz-maker",
            {"username": "student", "item_count": "4"},
        )
        with station_with_count:
            station_with_count_page = station_with_count.read().decode("utf-8")
        self.assertIn('value="4" placeholder="Enter the number of quiz items"', station_with_count_page)

        home_response = self.post("/home", {"username": "student"})
        with home_response:
            home_page = home_response.read().decode("utf-8")
        self.assertEqual(home_response.status, 200)
        self.assertIn("Welcome to EXAMGUARD", home_page)
        self.assertIn("Professor student", home_page)
        authenticate.assert_called_once_with("student", "a-long-password")

    def test_quiz_builder_creates_the_chosen_number_of_questions_for_both_types(self):
        for quiz_type, title in (
            ("true_false", "True or False"),
            ("identification", "Identification"),
        ):
            with self.subTest(quiz_type=quiz_type):
                response = self.post(
                    "/build-quiz",
                    {
                        "username": "student",
                        "quiz_type": quiz_type,
                        "item_count": "3",
                    },
                )
                with response:
                    page = response.read().decode("utf-8")

                self.assertEqual(response.status, 200)
                self.assertIn(f"<h1>{title}</h1>", page)
                self.assertEqual(page.count('class="question-field"'), 3)
                self.assertIn('id="question-1" name="question_1"', page)
                self.assertIn('id="question-3" name="question_3"', page)
                self.assertIn("textarea.answer-box", page)
                self.assertIn("grid-auto-flow: column", page)
                self.assertIn("height: auto; max-height: none; min-height: 0", page)
                self.assertIn("background: #75152f", page)
                self.assertIn('rows="2" required', page)
                self.assertIn("min-height: 68px", page)
                self.assertIn('name="item_count" value="3"', page)
                self.assertIn("Professor student", page)
                self.assertIn("saveModal.classList.add(\"visible\")", page)
                self.assertIn("Please add the questions.", page)
                self.assertIn("Please choose the answers.", page)
                self.assertIn("saveQuizButton.addEventListener(\"click\", openSaveModal)", page)
                self.assertIn('finalDashboardForm.action = "/final-dashboard"', page)
                self.assertNotIn(
                    '      saveModal.classList.add("visible");\n    }\n\n    if (linkButton',
                    page,
                )
                if quiz_type == "identification":
                    self.assertIn('id="answer-1" name="answer_1"', page)
                    self.assertIn('class="answer-box" id="answer-1"', page)
                    self.assertIn("Combine question numbers", page)
                    self.assertIn('id="link-number-1" type="checkbox" value="1"', page)
                    self.assertIn('id="link-number-3" type="checkbox" value="3"', page)
                    self.assertIn("one shared question", page)
                    self.assertIn('sharedField.className = "question-field shared-question-field"', page)
                    self.assertIn("Select 2 or 3 numbers", page)
                    self.assertIn("Choose consecutive numbers", page)
                    self.assertIn("number === ordered[index - 1] + 1", page)
                    self.assertIn(
                        'Array.from({ length: 5 }, (_, index) =>',
                        page,
                    )
                    self.assertIn(
                        '"Question " + numbers[0] + " (shared with "',
                        page,
                    )
                    self.assertIn(
                        'answer.setAttribute(\n            "aria-label",',
                        page,
                    )
                    self.assertNotIn('answerLabel.textContent = "Accepted answer "', page)
                    self.assertIn(
                        "Enter at least three acceptable answers. You can leave the other boxes empty; answers can be given in any order.",
                        page,
                    )
                    self.assertIn(
                        "sharedField.append(\n          sharedLabel,\n          sharedQuestion,\n          answerInstructions,\n          ...sharedAnswers",
                        page,
                    )
                else:
                    self.assertIn('data-answer="True"', page)
                    self.assertIn('data-answer="False"', page)
                    self.assertIn('id="quiz-type" type="hidden" value="true_false"', page)
                    self.assertNotIn('class="answer-box" id="answer-1"', page)
                    self.assertNotIn("Combine question numbers", page)

    def test_save_quiz_post_stores_validated_quiz(self):
        quiz_data = [
            {
                "numbers": [1],
                "question": "The Earth is round.",
                "answer": "True",
            },
            {
                "numbers": [2],
                "question": "The Sun orbits the Earth.",
                "answer": "False",
            },
        ]
        with patch("login.save_quiz") as save_quiz:
            response = self.post(
                "/save-quiz",
                {
                    "username": "student",
                    "quiz_type": "true_false",
                    "quiz_data": json.dumps(quiz_data),
                },
            )
            with response:
                body = response.read().decode("utf-8")

        self.assertEqual(response.status, 201)
        self.assertEqual(json.loads(body), {"message": "Quiz saved."})
        save_quiz.assert_called_once_with("student", "true_false", quiz_data)

    def test_final_dashboard_displays_user_quizzes_and_questions(self):
        quizzes = [
            {
                "quiz_id": 12,
                "quiz_type": "true_false",
                "quiz_data": [
                    {
                        "numbers": [1],
                        "question": "The Earth is round.",
                        "answer": "True",
                    }
                ],
            },
            {
                "quiz_id": 18,
                "quiz_type": "identification",
                "quiz_data": [
                    {
                        "numbers": [1, 2],
                        "question": "Name both colors.",
                        "answer": ["Blue", "green", "Red", "Yellow", "Orange"],
                    }
                ],
            },
        ]
        with patch("login.get_saved_quizzes", return_value=quizzes) as get_quizzes:
            response = self.post("/final-dashboard", {"username": "jane doe"})
            with response:
                page = response.read().decode("utf-8")

        self.assertEqual(response.status, 200)
        self.assertIn("Final Dashboard", page)
        self.assertIn("<h1>The Quiz is Saved</h1>", page)
        self.assertIn('class="quiz-view"><div class="quiz-buttons"', page)
        self.assertIn('class="question-grid"', page)
        self.assertIn(">Quiz 1</button>", page)
        self.assertIn(">Quiz 2</button>", page)
        self.assertIn(".quiz-button { flex: 0 0 auto; width: 100%; min-height: 30px", page)
        self.assertIn("The Earth is round.", page)
        self.assertIn("<li>Blue</li>", page)
        self.assertIn("<li>green</li>", page)
        self.assertIn("<li>Red</li>", page)
        self.assertIn("<li>Yellow</li>", page)
        self.assertIn("<li>Orange</li>", page)
        self.assertIn("Answers can be given in any order.", page)
        self.assertIn("max-height: none; overflow: visible", page)
        self.assertIn("height: auto; grid-template-rows: auto", page)
        self.assertIn("data-quiz-target=\"quiz-panel-1\"", page)
        self.assertIn(">Menu</button>", page)
        self.assertIn("width: min(560px, 94vw)", page)
        self.assertIn(".quiz-buttons { display: flex; flex-direction: column;", page)
        self.assertIn(".dashboard-actions { display: flex; flex-direction: column;", page)
        self.assertIn('action="/generate-pdf-link" method="post"', page)
        self.assertIn(">Generate quiz link</button>", page)
        self.assertIn(
            '<form action="/home" method="post">',
            page,
        )
        get_quizzes.assert_called_once_with("jane doe")

    def test_generate_pdf_link_opens_pdf(self):
        quiz = {
            "quiz_id": 12,
            "quiz_type": "true_false",
            "quiz_data": [
                {
                    "numbers": [1],
                    "question": "The Earth is round.",
                    "answer": "True",
                }
            ],
        }
        with patch("login.get_saved_quizzes", return_value=[quiz]):
            response = self.post(
                "/generate-pdf-link",
                {"username": "student", "quiz_id": "12"},
            )
            with response:
                link_page = response.read().decode("utf-8")

        self.assertEqual(response.status, 200)
        self.assertIn("Quiz link generated", link_page)
        self.assertIn(
            f'value="{self.base_url}/quiz-pdf/12"',
            link_page,
        )
        self.assertIn(
            f'<a href="{self.base_url}/quiz-pdf/12">Open quiz PDF</a>',
            link_page,
        )
        self.assertIn('id="copy-link" type="button">Copy link', link_page)

        with patch("login.get_saved_quiz", return_value=quiz):
            with urlopen(f"{self.base_url}/quiz-pdf/12") as pdf_response:
                pdf = pdf_response.read()
                content_type = pdf_response.headers.get("Content-Type")
                content_disposition = pdf_response.headers.get("Content-Disposition")

        self.assertEqual(pdf_response.status, 200)
        self.assertEqual(content_type, "application/pdf")
        self.assertEqual(
            content_disposition,
            'inline; filename="examguard-quiz-12.pdf"',
        )
        self.assertTrue(pdf.startswith(b"%PDF-"))
        self.assertTrue(pdf.rstrip().endswith(b"%%EOF"))

    def test_generate_pdf_link_rejects_quizzes_not_owned_by_username(self):
        with patch("login.get_saved_quizzes", return_value=[]):
            response = self.post(
                "/generate-pdf-link",
                {"username": "student", "quiz_id": "12"},
            )
            with response:
                body = response.read().decode("utf-8")

        self.assertEqual(response.status, 404)
        self.assertEqual(body, "Quiz not found")

    def test_generate_pdf_link_uses_configured_public_base_url(self):
        quiz = {
            "quiz_id": 12,
            "quiz_type": "identification",
            "quiz_data": [
                {"numbers": [1], "question": "A question", "answer": "An answer"}
            ],
        }
        with (
            patch.dict(os.environ, {"EXAMGUARD_PUBLIC_URL": "https://quiz.example/"}),
            patch("login.get_saved_quizzes", return_value=[quiz]),
        ):
            response = self.post(
                "/generate-pdf-link",
                {"username": "student", "quiz_id": "12"},
            )
            with response:
                page = response.read().decode("utf-8")

        self.assertEqual(response.status, 200)
        self.assertIn('value="https://quiz.example/quiz-pdf/12"', page)
        self.assertIn(
            '<a href="https://quiz.example/quiz-pdf/12">Open quiz PDF</a>',
            page,
        )

    def test_public_quiz_escapes_questions_and_hides_answers(self):
        quiz = {
            "quiz_id": 3,
            "quiz_type": "identification",
            "quiz_data": [
                {
                    "numbers": [1],
                    "question": "<script>alert(1)</script>",
                    "answer": "Secret answer",
                }
            ],
        }
        with patch("login.get_saved_quiz", return_value=quiz):
            with urlopen(f"{self.base_url}/quiz/3") as response:
                page = response.read().decode("utf-8")

        self.assertEqual(response.status, 200)
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", page)
        self.assertNotIn("<script>alert(1)</script>", page)
        self.assertNotIn("Secret answer", page)

    def test_final_dashboard_escapes_saved_content(self):
        from login import render_final_dashboard

        page = render_final_dashboard(
            "<script>alert(1)</script>",
            [
                {
                    "quiz_id": 1,
                    "quiz_type": "identification",
                    "quiz_data": [
                        {
                            "numbers": [1],
                            "question": "<script>alert(1)</script>",
                            "answer": "<b>unsafe</b>",
                        }
                    ],
                }
            ],
        ).decode("utf-8")

        self.assertNotIn("<script>alert(1)</script>", page)
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", page)
        self.assertIn("&lt;b&gt;unsafe&lt;/b&gt;", page)

    def test_save_quiz_post_rejects_incomplete_quiz_without_writing(self):
        with patch("login.save_quiz") as save_quiz:
            response = self.post(
                "/save-quiz",
                {
                    "username": "student",
                    "quiz_type": "identification",
                    "quiz_data": json.dumps(
                        [
                            {
                                "numbers": [1],
                                "question": " ",
                                "answer": "An answer",
                            }
                        ]
                    ),
                },
            )
            with response:
                body = response.read().decode("utf-8")

        self.assertEqual(response.status, 400)
        self.assertIn("every question and answer", json.loads(body)["error"])
        save_quiz.assert_not_called()

    def test_save_quiz_post_accepts_linked_identification_questions(self):
        quiz_data = [
            {
                "numbers": [1, 2],
                "question": "Name both colors.",
                "answer": ["Blue", "green", "Red", "Yellow", "Orange"],
            },
            {
                "numbers": [3],
                "question": "Name another color.",
                "answer": "Red",
            },
        ]
        with patch("login.save_quiz") as save_quiz:
            response = self.post(
                "/save-quiz",
                {
                    "username": "student",
                    "quiz_type": "identification",
                    "quiz_data": json.dumps(quiz_data),
                },
            )
            with response:
                body = response.read().decode("utf-8")

        self.assertEqual(response.status, 201)
        self.assertEqual(json.loads(body), {"message": "Quiz saved."})
        save_quiz.assert_called_once_with("student", "identification", quiz_data)

    def test_linked_three_identification_numbers_store_three_accepted_answers(self):
        quiz_data = [
            {
                "numbers": [1, 2, 3],
                "question": "Name three primary colors.",
                "answer": ["Red", "Blue", "Yellow"],
            }
        ]
        with patch("login.save_quiz") as save_quiz:
            response = self.post(
                "/save-quiz",
                {
                    "username": "student",
                    "quiz_type": "identification",
                    "quiz_data": json.dumps(quiz_data),
                },
            )
            with response:
                body = response.read().decode("utf-8")

        self.assertEqual(response.status, 201)
        self.assertEqual(json.loads(body), {"message": "Quiz saved."})
        save_quiz.assert_called_once_with("student", "identification", quiz_data)

    def test_linked_identification_numbers_reject_fewer_than_three_answers(self):
        with patch("login.save_quiz") as save_quiz:
            response = self.post(
                "/save-quiz",
                {
                    "username": "student",
                    "quiz_type": "identification",
                    "quiz_data": json.dumps(
                        [
                            {
                                "numbers": [1, 2],
                                "question": "Name both colors.",
                                "answer": ["Blue", "green"],
                            }
                        ]
                    ),
                },
            )
            with response:
                body = response.read().decode("utf-8")

        self.assertEqual(response.status, 400)
        self.assertIn("every question and answer", json.loads(body)["error"])
        save_quiz.assert_not_called()

    def test_quiz_builder_rejects_item_counts_outside_one_to_thirty(self):
        for item_count in ("0", "31"):
            with self.subTest(item_count=item_count):
                response = self.post(
                    "/build-quiz",
                    {
                        "username": "student",
                        "quiz_type": "identification",
                        "item_count": item_count,
                    },
                )
                with response:
                    message = response.read().decode("utf-8")

                self.assertEqual(response.status, 400)
                self.assertIn("between 1 and 30", message)

    def test_dashboard_greeting_uses_full_username(self):
        with (
            patch("login.authenticate_user", return_value=True),
            patch("login.count_quizzes", return_value=0),
        ):
            response = self.post(
                "/login",
                {"username": "jane doe", "password": "a-long-password"},
            )
            with response:
                page = response.read().decode("utf-8")

        self.assertEqual(response.status, 200)
        self.assertIn("Professor jane doe", page)

    def test_quiz_library_count_uses_saved_quizzes_for_username(self):
        with patch("login.count_quizzes", return_value=4) as count_quizzes:
            response = self.post("/home", {"username": "student"})
            with response:
                page = response.read().decode("utf-8")

        self.assertEqual(response.status, 200)
        self.assertIn('<p class="quiz-count">4</p>', page)
        count_quizzes.assert_called_once_with("student")

    def test_database_failure_is_reported_without_exposing_connection_details(self):
        with patch("login.authenticate_user", side_effect=RuntimeError("sensitive")):
            response = self.post(
                "/login",
                {"username": "student", "password": "a-long-password"},
            )
            with response:
                page = response.read().decode("utf-8")

        self.assertEqual(response.status, 503)
        self.assertIn("The account database is unavailable", page)
        self.assertNotIn("sensitive", page)

    def test_database_registration_saves_a_hash_not_the_password(self):
        import database

        cursor = MagicMock()
        cursor.fetchone.return_value = None
        connection = MagicMock()
        connection.cursor.return_value = cursor
        with (
            patch.dict(
                os.environ,
                {
                    "EXAMGUARD_DB_USER": "test-user",
                    "EXAMGUARD_DB_PASSWORD": "test-password",
                },
            ),
            patch("database.mysql.connector.connect", return_value=connection) as connect,
        ):
            created = database.register_user("student", "a-long-password")

        self.assertTrue(created)
        connect.assert_called_once_with(
            host="127.0.0.1",
            port=3306,
            database="newsirdom",
            user="test-user",
            password="test-password",
        )
        query, parameters = cursor.execute.call_args_list[1].args
        self.assertEqual(
            query,
            "INSERT INTO exgrd (player, password) VALUES (%s, %s)",
        )
        self.assertEqual(parameters[0], "student")
        self.assertNotEqual(parameters[1], "a-long-password")
        self.assertTrue(verify_password("a-long-password", parameters[1]))
        connection.commit.assert_called_once_with()

    def test_database_authentication_verifies_the_stored_hash(self):
        import database

        cursor = MagicMock()
        cursor.fetchone.return_value = (hash_password("a-long-password"),)
        connection = MagicMock()
        connection.cursor.return_value = cursor
        with (
            patch.dict(os.environ, {"EXAMGUARD_DB_USER": "test-user"}),
            patch("database.mysql.connector.connect", return_value=connection),
        ):
            authenticated = database.authenticate_user(
                "student",
                "a-long-password",
            )

        self.assertTrue(authenticated)
        self.assertEqual(
            cursor.execute.call_args.args,
            ("SELECT password FROM exgrd WHERE player = %s LIMIT 1", ("student",)),
        )
        connection.close.assert_called_once_with()

    def test_database_saves_quiz_to_configured_quiz_database_and_table(self):
        import database

        cursor = MagicMock()
        connection = MagicMock()
        connection.cursor.return_value = cursor
        quiz_data = [
            {
                "numbers": [1],
                "question": "A question",
                "answer": "An answer",
            }
        ]
        with (
            patch.dict(
                os.environ,
                {
                    "EXAMGUARD_DB_NAME": "account-database",
                    "EXAMGUARD_DB_USER": "test-user",
                },
            ),
            patch(
                "database.mysql.connector.connect",
                return_value=connection,
            ) as connect,
        ):
            database.save_quiz("student", "identification", quiz_data)

        self.assertEqual(
            connect.call_args.kwargs["database"],
            "sirdomq",
        )
        self.assertEqual(
            cursor.execute.call_args.args,
            (
                "INSERT INTO quizzesq (username, Quiz_type, Quiz_data) "
                "VALUES (%s, %s, %s)",
                ("student", "identification", json.dumps(quiz_data, ensure_ascii=False)),
            ),
        )
        connection.commit.assert_called_once_with()
        connection.close.assert_called_once_with()

    def test_database_counts_quizzes_by_username(self):
        import database

        cursor = MagicMock()
        cursor.fetchone.return_value = (5,)
        connection = MagicMock()
        connection.cursor.return_value = cursor
        with (
            patch.dict(os.environ, {"EXAMGUARD_DB_USER": "test-user"}),
            patch(
                "database.mysql.connector.connect",
                return_value=connection,
            ) as connect,
        ):
            quiz_count = database.count_quizzes("student")

        self.assertEqual(quiz_count, 5)
        self.assertEqual(connect.call_args.kwargs["database"], "sirdomq")
        cursor.execute.assert_called_once_with(
            "SELECT COUNT(*) FROM quizzesq WHERE username = %s",
            ("student",),
        )
        connection.close.assert_called_once_with()

    def test_database_loads_saved_quiz_records_for_username(self):
        import database

        quiz_data = [
            {
                "numbers": [1],
                "question": "A question",
                "answer": "An answer",
            }
        ]
        cursor = MagicMock()
        cursor.fetchall.return_value = (
            (7, "identification", json.dumps(quiz_data)),
        )
        connection = MagicMock()
        connection.cursor.return_value = cursor
        with (
            patch.dict(os.environ, {"EXAMGUARD_DB_USER": "test-user"}),
            patch(
                "database.mysql.connector.connect",
                return_value=connection,
            ) as connect,
        ):
            quizzes = database.get_saved_quizzes("student")

        self.assertEqual(
            quizzes,
            [
                {
                    "quiz_id": 7,
                    "quiz_type": "identification",
                    "quiz_data": quiz_data,
                }
            ],
        )
        self.assertEqual(connect.call_args.kwargs["database"], "sirdomq")
        cursor.execute.assert_called_once_with(
            "SELECT quiz_ID, Quiz_type, Quiz_data FROM quizzesq "
            "WHERE username = %s ORDER BY quiz_ID",
            ("student",),
        )
        connection.close.assert_called_once_with()

    def test_database_registration_skips_an_existing_username(self):
        import database

        cursor = MagicMock()
        cursor.fetchone.return_value = (1,)
        connection = MagicMock()
        connection.cursor.return_value = cursor
        with (
            patch.dict(os.environ, {"EXAMGUARD_DB_USER": "test-user"}),
            patch("database.mysql.connector.connect", return_value=connection),
        ):
            created = database.register_user("student", "a-long-password")

        self.assertFalse(created)
        cursor.execute.assert_called_once_with(
            "SELECT 1 FROM exgrd WHERE player = %s LIMIT 1",
            ("student",),
        )
        connection.commit.assert_not_called()

    def test_main_opens_and_serves_the_local_website(self):
        server = MagicMock()
        server.__enter__.return_value = server
        server.serve_forever.side_effect = KeyboardInterrupt

        with (
            patch("main.ThreadingHTTPServer", return_value=server),
            patch("main.webbrowser.open", return_value=True) as open_browser,
            patch("main.check_database") as check_database,
        ):
            with self.assertRaises(KeyboardInterrupt):
                main.main()

        check_database.assert_called_once_with()
        open_browser.assert_called_once_with("http://127.0.0.1:8000")
        server.serve_forever.assert_called_once_with()

    def test_database_config_defaults_to_the_verified_local_server(self):
        from database import database_config

        with patch.dict(os.environ, {}, clear=True):
            config = database_config()

        self.assertEqual(
            config,
            {
                "host": "127.0.0.1",
                "port": 3306,
                "database": "newsirdom",
                "user": "root",
                "password": "",
            },
        )

    def test_database_health_check_verifies_the_expected_table(self):
        import database

        cursor = MagicMock()
        connection = MagicMock()
        connection.cursor.return_value = cursor
        with patch("database.mysql.connector.connect", return_value=connection) as connect:
            database.check_database()

        connect.assert_called_once_with(
            host="127.0.0.1",
            port=3306,
            database="newsirdom",
            user="root",
            password="",
            connection_timeout=5,
        )
        cursor.execute.assert_called_once_with(
            "SELECT userid, player, password FROM exgrd LIMIT 0"
        )
        connection.close.assert_called_once_with()


if __name__ == "__main__":
    unittest.main()
