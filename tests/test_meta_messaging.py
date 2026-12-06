import hashlib
import hmac
import json
import os
import unittest
from unittest.mock import patch

from flask import Flask

from meta_messaging import register_meta_messaging


class MetaMessagingWebhookTests(unittest.TestCase):
    def setUp(self):
        self.app = Flask(__name__)
        self.app.config["TESTING"] = True
        self.app.secret_key = "test"
        self.logger = self.app.logger
        register_meta_messaging(
            self.app, None, None, None,
            lambda value, limit: str(value or "")[:limit],
            lambda: None, self.logger
        )
        self.client = self.app.test_client()

    def test_verify_token_returns_challenge(self):
        with patch.dict(os.environ, {"META_VERIFY_TOKEN": "verify-secret"}):
            response = self.client.get(
                "/webhooks/meta/messaging",
                query_string={
                    "hub.mode": "subscribe",
                    "hub.verify_token": "verify-secret",
                    "hub.challenge": "challenge-123"
                }
            )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_data(as_text=True), "challenge-123")

    def test_rejects_invalid_signature(self):
        with patch.dict(os.environ, {"META_APP_SECRET": "app-secret"}):
            response = self.client.post(
                "/webhooks/meta/messaging",
                data=b'{"object":"page","entry":[]}',
                headers={"X-Hub-Signature-256": "sha256=invalid"},
                content_type="application/json"
            )
        self.assertEqual(response.status_code, 401)

    def test_accepts_signed_empty_page_event_without_sending_messages(self):
        secret = "app-secret"
        payload = json.dumps(
            {"object": "page", "entry": []}, separators=(",", ":")
        ).encode("utf-8")
        signature = "sha256=" + hmac.new(
            secret.encode("utf-8"), payload, hashlib.sha256
        ).hexdigest()
        with patch.dict(os.environ, {
            "META_APP_SECRET": secret,
            "META_SOCIAL_AUTO_REPLY_ENABLED": "false"
        }):
            response = self.client.post(
                "/webhooks/meta/messaging",
                data=payload,
                headers={"X-Hub-Signature-256": signature},
                content_type="application/json"
            )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json()["processed"], 0)


if __name__ == "__main__":
    unittest.main()
