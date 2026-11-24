import subprocess
import unittest
from tempfile import TemporaryDirectory
from unittest.mock import patch

from kenna.app import Application
from kenna.providers import DemoProvider
from kenna.questions import ask_local, validate_question


class LocalQuestions(unittest.TestCase):
    def test_label_is_data_and_explicit_cancel_stops(self):
        prompt = 'What is your app called? "Test"'
        with patch("kenna.questions.sys.platform", "darwin"), patch("kenna.questions.subprocess.run") as run:
            run.return_value = subprocess.CompletedProcess([], 0, "answered:Blue Cat\n")
            self.assertEqual(ask_local({"prompt": prompt}), {"status": "answered", "answer": "Blue Cat"})
            self.assertIn(prompt, run.call_args.args[0])
            self.assertNotIn(prompt, run.call_args.kwargs["input"])
            run.return_value = subprocess.CompletedProcess([], 0, "cancelled\n")
            self.assertEqual(ask_local({"prompt": "Daily budget?", "choices": ["$10", "$20"]}), {"status": "cancelled"})

    def test_unavailable_gui_and_unexpected_choice_return_original_question(self):
        spec = {"prompt": "Which account?", "choices": ["One", "Two"]}
        fallback = {"status": "host_question_required", **spec}
        with patch("kenna.questions.sys.platform", "linux"):
            self.assertEqual(ask_local(spec), fallback)
        with patch("kenna.questions.sys.platform", "darwin"), patch("kenna.questions.subprocess.run") as run:
            run.return_value = subprocess.CompletedProcess([], 0, "answered:Other\n")
            self.assertEqual(ask_local(spec), fallback)

    def test_invalid_question(self):
        for question in [{"prompt": " "}, {"prompt": "A", "choices": "abc"}, {"prompt": "A", "choices": ["x", " x"]}]:
            with self.subTest(question=question), self.assertRaises(ValueError):
                validate_question(question)

    def test_demo_cannot_start_form_or_write_credentials(self):
        with TemporaryDirectory() as directory:
            app = Application(directory, DemoProvider(directory + "/demo.json"))
            for fn, args in [(app.start_meta_connection, ()), (app.connect_meta_token, ("mock",))]:
                with self.assertRaisesRegex(ValueError, "offline"):
                    fn(*args)
