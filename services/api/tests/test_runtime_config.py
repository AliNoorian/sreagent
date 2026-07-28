from __future__ import annotations

import os
import unittest
from unittest.mock import patch

from app.config import read_secret


class SecretFileTests(unittest.TestCase):
    def test_explicit_inline_secret_wins_over_file(self):
        with patch.dict(
            os.environ,
            {
                "TEST_INLINE_SECRET": "inline-value",
                "TEST_SECRET_FILE": "/does/not/exist",
            },
        ):
            self.assertEqual(
                read_secret("TEST_INLINE_SECRET", "TEST_SECRET_FILE"),
                "inline-value",
            )

    def test_configured_missing_secret_file_fails_closed(self):
        with patch.dict(
            os.environ,
            {
                "TEST_INLINE_SECRET": "",
                "TEST_SECRET_FILE": "/does/not/exist",
            },
        ):
            with self.assertRaisesRegex(RuntimeError, "Cannot read"):
                read_secret("TEST_INLINE_SECRET", "TEST_SECRET_FILE")
