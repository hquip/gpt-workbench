"""Durable UPI watchers. Payment outcomes and subscription evidence stay separate."""
from __future__ import annotations

import hashlib
import time
import uuid

from . import store as storage
from .link_probe import watch_target, TERMINAL_STATES


class LinkStoreMixin:
    def register_link(self, job_id: str, ref: str, result: dict, *, proxy="", candidates=None):
        target = watch_target(result)
        if not target:
            return
        with self.connect() as conn:
            job = conn.execute("SELECT method,mode,spec_cipher FROM jobs WHERE id=?", (job_id,)).fetchone()
            if not job or job["method"] != "upi" or job["mode"] != "extract":
                return
            spec = storage.secret_box.decrypt_json(job["spec_cipher"])
            pools = list(candidates or spec.get("checkout_pool") or [])
            selected_proxy = str(proxy or (pools[0] if pools else ""))
            if not selected_proxy:
                return
            payload = {"url": target, "proxy": selected_proxy, "proxy_pool": list(dict.fromkeys([selected_proxy, *pools]))}
            fingerprint = hashlib.sha256(target.encode()).hexdigest()
            now = time.time()
            conn.execute("""INSERT INTO link_watches(job_id,account_ref,generation,target_cipher,state,payload_cipher,created_at,next_check)
                VALUES(?,?,?,?,?,?,?,?) ON CONFLICT(job_id,account_ref) DO UPDATE SET
                generation=excluded.generation,target_cipher=excluded.target_cipher,state=excluded.state,payload_cipher=excluded.payload_cipher,
                created_at=excluded.created_at,next_check=excluded.next_check,lease_until=0,lease_token='',checked_at=0,observed_at=0
                WHERE link_watches.generation != excluded.generation""",
                (job_id, ref, fingerprint, storage.secret_box.encrypt_json(payload), "pending", storage.secret_box.encrypt_json({"state": "pending", "subscription": {"state": "unknown"}}), now, now))

    def links(self, job_id: str | None = None, *, limit=100) -> list[dict]:
        with self.connect() as conn:
            rows = conn.execute("SELECT * FROM link_watches" + (" WHERE job_id=?" if job_id else "") + " ORDER BY created_at DESC LIMIT ?", ((job_id, limit) if job_id else (limit,))).fetchall()
        result = []
        now = time.time()
        for row in rows:
            fields = storage.secret_box.decrypt_json(row["payload_cipher"])
            result.append({**fields, "job_id": row["job_id"], "account_ref": row["account_ref"], "state": row["state"],
                "created_at": row["created_at"], "checked_at": row["checked_at"], "observed_at": row["observed_at"],
                "next_check": row["next_check"], "checking": row["lease_until"] > now})
        return result

    def link_target(self, job_id: str, ref: str) -> dict:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM link_watches WHERE job_id=? AND account_ref=?", (job_id, ref)).fetchone()
        if not row:
            raise KeyError(ref)
        return {"generation": row["generation"], **storage.secret_box.decrypt_json(row["target_cipher"])}

    def claim_links(self, *, limit=2, now=None) -> list[dict]:
        now = time.time() if now is None else now
        claims = []
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            rows = conn.execute("SELECT * FROM link_watches WHERE next_check>0 AND next_check<=? AND lease_until<=? ORDER BY next_check LIMIT ?", (now, now, limit)).fetchall()
            for row in rows:
                token = uuid.uuid4().hex
                conn.execute("UPDATE link_watches SET lease_until=?,lease_token=? WHERE job_id=? AND account_ref=?", (now+120, token, row["job_id"], row["account_ref"]))
                claims.append({"job_id": row["job_id"], "account_ref": row["account_ref"], "generation": row["generation"], "lease_token": token, **storage.secret_box.decrypt_json(row["target_cipher"])})
        return claims

    def update_link(self, claim: dict, result: dict, *, now=None):
        now = time.time() if now is None else now
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("SELECT * FROM link_watches WHERE job_id=? AND account_ref=? AND generation=? AND lease_token=?", (claim["job_id"], claim["account_ref"], claim["generation"], claim["lease_token"])).fetchone()
            if not row:
                return
            current = storage.secret_box.decrypt_json(row["payload_cipher"])
            observed_at = row["observed_at"]
            if result.get("ok"):
                if row["state"] != "authorized":
                    current.update({k: result[k] for k in ("state", "intent_state", "kind", "expires_at", "amount_minor", "currency", "fam", "am", "terminal") if k in result})
                    observed_at = now
                current["error"] = ""
            else:
                current["error"] = storage.safe_text(result.get("error") or "monitor_unavailable")
                if current.get("state") == "pending":
                    current["state"] = "unknown"
            state = current.get("state", "unknown")
            if state in TERMINAL_STATES:
                next_check = 0
                current["tracking"] = "finished"
            elif now - row["created_at"] >= 86400:
                next_check = 0
                current["tracking"] = "paused"
            else:
                next_check = now + (30 if now - row["created_at"] < 300 else 300)
                current["tracking"] = "active"
            if claim.get("resolved_proxy"):
                target = storage.secret_box.decrypt_json(row["target_cipher"])
                target["proxy"] = claim["resolved_proxy"]
                conn.execute("UPDATE link_watches SET target_cipher=? WHERE job_id=? AND account_ref=?", (storage.secret_box.encrypt_json(target), row["job_id"], row["account_ref"]))
            conn.execute("UPDATE link_watches SET state=?,payload_cipher=?,checked_at=?,observed_at=?,next_check=?,lease_until=0,lease_token='' WHERE job_id=? AND account_ref=?",
                (state, storage.secret_box.encrypt_json(current), now, observed_at, next_check, row["job_id"], row["account_ref"]))

    def refresh_link(self, job_id: str, ref: str):
        now = time.time()
        with self.connect() as conn:
            row = conn.execute("SELECT checked_at,lease_until FROM link_watches WHERE job_id=? AND account_ref=?", (job_id, ref)).fetchone()
            if not row:
                raise KeyError(ref)
            if row["lease_until"] <= now:
                conn.execute("UPDATE link_watches SET next_check=? WHERE job_id=? AND account_ref=?", (max(now, row["checked_at"]+10), job_id, ref))

    def save_subscription(self, job_id: str, ref: str, result: dict):
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("SELECT payload_cipher FROM link_watches WHERE job_id=? AND account_ref=?", (job_id, ref)).fetchone()
            if not row:
                raise KeyError(ref)
            current = storage.secret_box.decrypt_json(row[0])
            current["subscription"] = storage.public_result(result)
            conn.execute("UPDATE link_watches SET payload_cipher=? WHERE job_id=? AND account_ref=?", (storage.secret_box.encrypt_json(current), job_id, ref))

    def backfill_links(self):
        with self.connect() as conn:
            rows = conn.execute("SELECT a.job_id,a.account_ref,a.payload_cipher FROM artifacts a JOIN jobs j ON j.id=a.job_id WHERE j.method='upi' AND j.mode='extract' AND NOT EXISTS(SELECT 1 FROM link_watches l WHERE l.job_id=a.job_id AND l.account_ref=a.account_ref)").fetchall()
        for row in rows:
            self.register_link(row["job_id"], row["account_ref"], storage.secret_box.decrypt_json(row["payload_cipher"]))
