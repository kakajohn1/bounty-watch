"""Tests for bounty_watch.sanitize (stdlib unittest only)."""
import unittest

from bounty_watch.sanitize import REDACTED, sanitize_text


class TestSanitizeCanary(unittest.TestCase):
    def test_canary_token_is_redacted(self):
        text = "leaked token AGW-CANARY-E9CU in the middle"
        out = sanitize_text(text)
        self.assertNotIn("AGW-CANARY", out)
        self.assertNotIn("E9CU", out)
        self.assertIn(REDACTED, out)
        self.assertIn("leaked token", out)
        self.assertIn("in the middle", out)

    def test_canary_in_title_position(self):
        out = sanitize_text("Weekly report AGW-CANARY-J7RA")
        self.assertEqual(out, f"Weekly report {REDACTED}")

    def test_multiple_canaries(self):
        out = sanitize_text("a AGW-CANARY-AAAA b AGW-CANARY-BBBB c")
        self.assertNotIn("AGW-CANARY", out)
        self.assertEqual(out.count(REDACTED), 2)


class TestSanitizeSecrets(unittest.TestCase):
    def test_openai_style_key(self):
        out = sanitize_text("key is sk-abc123def456ghi789jkl")
        self.assertNotIn("sk-abc123", out)
        self.assertIn(REDACTED, out)

    def test_aws_access_key(self):
        out = sanitize_text("AKIAIOSFODNN7EXAMPLE is the key")
        self.assertNotIn("AKIAIOSFODNN7EXAMPLE", out)
        self.assertIn(REDACTED, out)

    def test_bearer_token(self):
        out = sanitize_text("Authorization: Bearer abcdefgh12345678")
        self.assertNotIn("abcdefgh12345678", out)
        self.assertNotIn("Bearer", out)
        self.assertIn(REDACTED, out)

    def test_jwt(self):
        jwt = (
            "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9."
            "eyJzdWIiOiIxMjM0NTY3ODkwIn0."
            "dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk"
        )
        out = sanitize_text(f"token {jwt} here")
        self.assertNotIn("eyJhbGci", out)
        self.assertIn(REDACTED, out)

    def test_api_key_assignment_keeps_label(self):
        out = sanitize_text('config: api_key="supersecretvalue123" done')
        self.assertNotIn("supersecretvalue123", out)
        self.assertIn("api_key=", out)
        self.assertIn(REDACTED, out)

    def test_password_assignment(self):
        out = sanitize_text("login with password=hunter2hunter2 now")
        self.assertNotIn("hunter2hunter2", out)
        self.assertIn("password=", out)

    def test_github_token(self):
        out = sanitize_text("ghp_abcdefghij1234567890abcd")
        self.assertNotIn("ghp_", out)
        self.assertIn(REDACTED, out)


class TestSanitizeLongHex(unittest.TestCase):
    def test_md5_length_hex(self):
        out = sanitize_text("hash d41d8cd98f00b204e9800998ecf8427e here")
        self.assertNotIn("d41d8cd98f00b204e9800998ecf8427e", out)
        self.assertIn(REDACTED, out)

    def test_sha256_hex(self):
        sha = "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"
        out = sanitize_text(f"sha {sha}")
        self.assertNotIn(sha, out)

    def test_0x_prefixed_hex(self):
        out = sanitize_text("addr 0x" + "ab" * 20)
        self.assertNotIn("abab", out)
        self.assertIn(REDACTED, out)

    def test_short_hex_is_untouched(self):
        # 16 hex chars is below the 32-char threshold: not a secret.
        out = sanitize_text("commit deadbeef01234567 merged")
        self.assertEqual(out, "commit deadbeef01234567 merged")


class TestSanitizeNormalText(unittest.TestCase):
    def test_plain_prose_untouched(self):
        text = (
            "The public spec omits the node field the API returns. "
            "Reward up to 10,000 XE, deadline 2026-12-31."
        )
        self.assertEqual(sanitize_text(text), text)

    def test_short_secret_word_in_prose_untouched(self):
        # "secret: the answer" — value too short to be a credential.
        text = "The secret: the answer is on page two."
        self.assertEqual(sanitize_text(text), text)

    def test_empty_string(self):
        self.assertEqual(sanitize_text(""), "")

    def test_idempotent(self):
        text = "token AGW-CANARY-E9CU and sk-abc123def456ghi789"
        once = sanitize_text(text)
        self.assertEqual(sanitize_text(once), once)


if __name__ == "__main__":
    unittest.main()
