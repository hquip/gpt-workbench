import base64
import json
import time
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from sqlmodel import Session, SQLModel, create_engine

from api.actions import _apply_action_result
from core.db import AccountModel
from platforms.chatgpt.rt_backfill import RefreshTokenBackfiller
from platforms.chatgpt.status_probe import ProbeHTTPResult, probe_local_chatgpt_status
from platforms.chatgpt.token_refresh import TokenRefreshManager, TokenRefreshResult
from services.chatgpt_account_state import apply_chatgpt_status_policy
from services.chatgpt_credentials import refresh_saved_account
from services.chatgpt_rt_backfill import build_extra_patch


def sample_token(expires_at):
    payload = base64.urlsafe_b64encode(json.dumps({"exp": expires_at}).encode()).decode().rstrip("=")
    return f"x.{payload}.x"


class ChatGPTCredentialRepairTests(TestCase):
    def test_login_without_rt_reports_partial_update(self):
        backfill = RefreshTokenBackfiller(email="sample@example.invalid", password="placeholder")

        def login():
            backfill._active_flow = SimpleNamespace(result=SimpleNamespace(access_token="new-at"))

        with patch.object(backfill, "_try_login", side_effect=login):
            result = backfill.run()

        self.assertFalse(result.success)
        self.assertIn("未取得 Refresh Token", result.summary())
        self.assertEqual(build_extra_patch(result)["access_token"], "new-at")
        self.assertNotIn("refresh_token", build_extra_patch(result))

    def test_action_refresh_preserves_rt_when_result_has_no_rt(self):
        account = AccountModel(platform="chatgpt", email="sample@example.invalid", password="-")
        account.set_extra({"refresh_token": "old-rt"})
        result = {"ok": True, "data": {"access_token": "new-at", "refresh_token": ""}}
        _apply_action_result("chatgpt", "refresh_token", account, result, Mock())
        self.assertEqual(account.get_extra()["refresh_token"], "old-rt")
        self.assertEqual(account.token, "new-at")

    def test_manager_prefers_oauth_when_both_credentials_exist(self):
        manager = TokenRefreshManager()
        account = SimpleNamespace(refresh_token="old-rt", session_token="existing-session", client_id=None)
        result = TokenRefreshResult(success=True, access_token="new-at", refresh_token="new-rt")
        with patch.object(manager, "refresh_by_oauth_token", return_value=result) as oauth:
            with patch.object(manager, "refresh_by_session_token") as session:
                self.assertIs(manager.refresh_account(account), result)
        oauth.assert_called_once_with("old-rt", None)
        session.assert_not_called()

    def test_scheduled_refresh_persists_rotation_and_skips_accounts_managed_remotely(self):
        test_engine = create_engine("sqlite://")
        self.addCleanup(test_engine.dispose)
        SQLModel.metadata.create_all(test_engine)

        with Session(test_engine) as session:
            base = {"refresh_token": "old-rt", "access_token": sample_token(int(time.time()) + 60)}
            accounts = []
            for i in range(2):
                account = AccountModel(platform="chatgpt", email=f"{i}@example.invalid", password="-")
                extra = dict(base)
                if i == 1:
                    extra["sync_statuses"] = {"sub2api": {"uploaded": True}}
                account.set_extra(extra)
                accounts.append(account)
                session.add(account)
            session.commit()
            local_id, remote_id = [account.id for account in accounts]

        result = TokenRefreshResult(
            success=True, access_token=sample_token(int(time.time()) + 86400), refresh_token="rotated-rt"
        )
        with patch("services.chatgpt_credentials.engine", test_engine):
            with patch("services.account_inspection.resolve_probe_proxy", return_value=None):
                with patch.object(TokenRefreshManager, "refresh_by_oauth_token", return_value=result) as oauth:
                    self.assertIs(refresh_saved_account(local_id, automatic=True), result)
                    self.assertIsNone(refresh_saved_account(local_id, automatic=True))
                    self.assertIsNone(refresh_saved_account(remote_id, automatic=True))
        oauth.assert_called_once_with("old-rt", None)
        with Session(test_engine) as session:
            updated = session.get(AccountModel, local_id)
            self.assertEqual(updated.token, result.access_token)
            self.assertEqual(updated.get_extra()["access_token"], result.access_token)
            self.assertEqual(updated.get_extra()["refresh_token"], "rotated-rt")
            self.assertEqual(session.get(AccountModel, remote_id).get_extra()["refresh_token"], "old-rt")

    def test_categorizes_expiration_and_explicit_revocation(self):
        account = SimpleNamespace(extra={}, token=sample_token(1))
        for code, state in (("invalid_jwt", "access_token_expired"), ("token_revoked", "access_token_invalidated")):
            with self.subTest(code=code):
                failed = ProbeHTTPResult(401, {}, "", {"error": {"code": code}}, code, "")
                with patch("platforms.chatgpt.status_probe._probe_backend_me", return_value=failed):
                    self.assertEqual(probe_local_chatgpt_status(account)["auth"]["state"], state)

    def test_codex_rejection_does_not_invalidate_working_chatgpt_token(self):
        account = AccountModel(platform="chatgpt", email="sample@example.invalid", password="-", status="subscribed")
        probe = {
            "auth": {"state": "access_token_valid", "http_status": 200},
            "codex": {"state": "unauthorized", "http_status": 401},
        }
        self.assertEqual(apply_chatgpt_status_policy(account, local_probe=probe), "")
        self.assertEqual(account.status, "subscribed")

    def test_positive_checks_recover_previously_invalid_team_account(self):
        account = AccountModel(platform="chatgpt", email="sample@example.invalid", password="-", status="subscribed")
        account.set_extra({"team_invite": {"ok": True, "verified": True}})
        rejected = {"auth": {"state": "access_token_invalidated", "error_code": "token_revoked", "http_status": 401}}
        valid = {
            "auth": {"state": "access_token_valid", "http_status": 200},
            "codex": {"state": "usable", "http_status": 200},
        }
        self.assertEqual(apply_chatgpt_status_policy(account, local_probe=rejected), "auth_revoked")
        self.assertEqual(account.status, "invalid")
        self.assertEqual(apply_chatgpt_status_policy(account, local_probe=valid), "auth_recovered")
        self.assertEqual(account.status, "subscribed")
