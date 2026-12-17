import base64
import json
import time
from urllib.parse import parse_qs, urlparse

from core.db import AccountModel
from services.cockpit_tools_push import (
    CockpitToolsTicketStore,
    build_cockpit_tools_bundle,
    build_cockpit_tools_codex_item,
    build_deep_link,
    normalize_public_base_url,
)


def _make_jwt(payload: dict) -> str:
    header = base64.urlsafe_b64encode(b'{"alg":"RS256","typ":"JWT"}').decode().rstrip("=")
    body = base64.urlsafe_b64encode(json.dumps(payload).encode()).decode().rstrip("=")
    return f"{header}.{body}.sig"


def _make_account(
    *,
    account_id: int,
    email: str,
    password: str = "Pw123456!",
    token: str = "",
    extra: dict | None = None,
) -> AccountModel:
    acc = AccountModel(
        id=account_id,
        platform="chatgpt",
        email=email,
        password=password,
        token=token,
        status="subscribed",
    )
    acc.set_extra(extra or {})
    return acc


def test_build_full_token_and_team_metadata():
    at = _make_jwt(
        {
            "sub": "auth0|u1",
            "https://api.openai.com/auth": {
                "chatgpt_account_id": "acc-personal-1",
                "chatgpt_user_id": "user-1",
                "chatgpt_plan_type": "team",
                "chatgpt_subscription_active_until": "2027-01-01T00:00:00Z",
                "organization_id": "org-1",
            },
        }
    )
    idt = _make_jwt(
        {
            "email": "full@example.com",
            "https://api.openai.com/auth": {
                "chatgpt_account_id": "acc-personal-1",
                "organization_id": "org-from-id",
            },
        }
    )
    acc = _make_account(
        account_id=101,
        email="full@example.com",
        token=at,
        extra={
            "access_token": at,
            "refresh_token": "rt_valid_123",
            "id_token": idt,
            "totp_secret": "JBSWY3DPEHPK3PXP",
            "mailapi_url": "https://mail.example.com/inbox/abc",
            "team_invite": {"ok": True, "workspace_name": "AlphaTeam", "workspace_id": "ws-team-1"},
        },
    )

    item, err = build_cockpit_tools_codex_item(
        acc,
        group_name="自用 Team",
        tags=["register", "team", "Team"],
        include_secrets=True,
    )
    assert err is None
    assert item is not None
    assert item["email"] == "full@example.com"
    assert item["id_token"] == idt
    assert item["access_token"] == at
    assert item["refresh_token"] == "rt_valid_123"
    assert item["account_id"] == "acc-personal-1"
    assert item["organization_id"] == "org-from-id"
    assert item["plan_type"] == "team"
    assert item["account_password"] == "Pw123456!"
    assert item["two_factor_secret"] == "JBSWY3DPEHPK3PXP"
    assert item["mail_url"] == "https://mail.example.com/inbox/abc"
    assert item["group_name"] == "自用 Team"
    assert item["tags"] == ["register", "team"]
    assert "AlphaTeam" in item["account_note"]


def test_build_access_token_only_no_fake_id_token():
    at = _make_jwt(
        {
            "https://api.openai.com/auth": {
                "chatgpt_account_id": "acc-at-only",
                "chatgpt_user_id": "user-at",
                "chatgpt_plan_type": "free",
            }
        }
    )
    acc = _make_account(
        account_id=102,
        email="atonly@example.com",
        token=at,
        extra={"access_token": at, "refresh_token": "", "id_token": ""},
    )

    item, err = build_cockpit_tools_codex_item(acc, include_secrets=False)
    assert err is None
    assert item is not None
    assert item["access_token"] == at
    assert "id_token" not in item
    assert "refresh_token" not in item
    assert "account_password" not in item
    assert "two_factor_secret" not in item
    assert item["account_id"] == "acc-at-only"


def test_bundle_skips_accounts_without_credentials():
    at = _make_jwt({"https://api.openai.com/auth": {"chatgpt_account_id": "acc-ok"}})
    ok_acc = _make_account(account_id=1, email="ok@example.com", token=at, extra={"access_token": at})
    empty_acc = _make_account(account_id=2, email="empty@example.com", token="", extra={})

    built = build_cockpit_tools_bundle([ok_acc, empty_acc], group_name="Pool")
    assert built["bundle"]["provider"] == "codex"
    assert len(built["bundle"]["items"]) == 1
    assert built["account_ids"] == [1]
    assert len(built["skipped"]) == 1
    assert built["skipped"][0]["email"] == "empty@example.com"


def test_deep_link_and_ticket_store_lifecycle():
    store = CockpitToolsTicketStore()
    ticket = store.create(
        bundle={"provider": "codex", "items": [{"email": "a@b.com", "refresh_token": "rt_1"}]},
        account_ids=[1],
        emails=["a@b.com"],
        group_name="G1",
        ttl_seconds=60,
        max_downloads=2,
    )
    st0 = store.get_status(ticket.ticket_id)
    assert st0["exists"] is True
    assert st0["fetched"] is False

    import_url = f"{normalize_public_base_url('https://your-panel.example.com/')}/api/cockpit-tools/bundle/{ticket.ticket_id}"
    deep_link = build_deep_link(import_url=import_url, activate=True)
    parsed = urlparse(deep_link)
    qs = parse_qs(parsed.query)
    assert parsed.scheme == "cockpit-tools"
    assert parsed.netloc == "import"
    assert qs["provider"] == ["codex"]
    assert qs["import_url"] == [import_url]
    assert qs["auto_import"] == ["1"]
    assert qs["activate"] == ["1"]

    got1 = store.consume(ticket.ticket_id)
    assert got1 is not None and got1.fetch_count == 1
    st1 = store.get_status(ticket.ticket_id)
    assert st1["fetched"] is True
    assert st1["fetch_count"] == 1

    got2 = store.consume(ticket.ticket_id)
    assert got2 is not None and got2.fetch_count == 2
    assert store.consume(ticket.ticket_id) is None

    # Expiry check
    ticket.expires_at = time.time() - 1
    assert store.get_status(ticket.ticket_id)["exists"] is False
