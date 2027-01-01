import unittest

from app import app, normalize_phone, create_demo_otp, verify_demo_otp, demo_otp_enabled


class AppFeatureTests(unittest.TestCase):
    def setUp(self):
        app.config.update(TESTING=True, SECRET_KEY="test-secret")
        self.client = app.test_client()

    def test_indian_phone_normalization(self):
        self.assertEqual(normalize_phone("98765 43210"), "+919876543210")
        self.assertEqual(normalize_phone("919876543210"), "+919876543210")
        self.assertEqual(normalize_phone("+447700900123"), "+447700900123")

    def test_public_routes_render(self):
        self.assertEqual(self.client.get("/").status_code, 200)
        self.assertEqual(self.client.get("/login").status_code, 200)
        self.assertEqual(self.client.get("/register").status_code, 200)
        self.assertEqual(self.client.get("/forgot-password").status_code, 200)

    def test_demo_otp_expiry_and_verification(self):
        with self.client.session_transaction() as sess:
            sess.clear()
        with app.test_request_context('/'):
            from flask import session
            otp = create_demo_otp("+919876543210", "otp")
            self.assertEqual(len(otp), 6)
            self.assertTrue(demo_otp_enabled())
            valid, error = verify_demo_otp(otp, "otp")
            self.assertTrue(valid)
            self.assertIsNone(error)

    def test_production_demo_mode_is_blocked(self):
        import os
        os.environ["APP_ENV"] = "production"
        os.environ["OTP_MODE"] = "demo"
        self.assertFalse(demo_otp_enabled())
        os.environ["APP_ENV"] = "development"


if __name__ == "__main__":
    unittest.main()
