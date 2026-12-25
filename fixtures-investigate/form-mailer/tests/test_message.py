import unittest

from formmailer.message import subject


class SubjectTest(unittest.TestCase):
    def test_reads_the_subject(self):
        self.assertEqual(subject('form-data; subject="Hello"'), "Hello")

    def test_default(self):
        self.assertEqual(subject("form-data"), "(none)")
