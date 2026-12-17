from __future__ import annotations

import json
import os
import re
import sqlite3
import time
import uuid
from contextlib import contextmanager
from functools import lru_cache
from pathlib import Path

from core.secret_box import secret_box
from .link_store import LinkStoreMixin
from .account_summary import AccountSummaryMixin

ACTIVE = ("queued", "running", "stopping")
SENSITIVE_KEYS = {"access_token", "refresh_token", "oauth_refresh_token", "id_token", "password", "cookies", "cookie_header", "auth_context", "raw_output", "raw_output_tail", "blik_code", "cvc", "cvv", "card_number", "pan"}


def safe_text(value: object) -> str:
    text = str(value or "")[:4000]
    text = re.sub(r"(?i)(?:https?|socks5?h?)://[^\s\"'<>]+", "[地址已隐藏]", text)
    text = re.sub(r"eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+", "[令牌已隐藏]", text)
    text = re.sub(r"(?i)(bearer\s+|(?:access_token|refresh_token|password|cookie|authorization)\s*[:=]\s*)\S+", r"\1[已隐藏]", text)
    return text


def public_result(value):
    if isinstance(value, dict):
        result = {}
        for key, item in value.items():
            name = str(key).lower()
            if name in SENSITIVE_KEYS or "proxy" in name or name.startswith("raw_") or any(word in name for word in ("password","secret","cookie","auth_session")) or ("token" in name and name not in {"token_telemetry","token_hash","token_changed"}):
                continue
            if name in {"url", "link", "checkout_url", "redirect_url", "instructions_url", "hosted_instructions_url", "hosted_url"}:
                if isinstance(item, str) and item.startswith(("https://", "http://")):
                    result[key] = item[:16000]
            elif name == "qr_data":
                if isinstance(item, str) and re.match(r"^data:image/(png|jpeg|webp);base64,", item):
                    result[key] = item[:4_000_000]
            elif name in {"error", "detail", "message", "decision"}:
                result[key] = safe_text(item)
            else:
                result[key] = public_result(item)
        return result
    if isinstance(value, (list, tuple)):
        return [public_result(item) for item in value]
    return safe_text(value) if isinstance(value,str) else value


class PaymentStore(LinkStoreMixin,AccountSummaryMixin):
    def __init__(self, root: str | Path):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        try:
            self.root.chmod(0o700)
        except OSError:
            pass
        self.path = self.root / "jobs.db"
        with self.connect() as conn:
            conn.executescript("""
                PRAGMA journal_mode=WAL;
                CREATE TABLE IF NOT EXISTS jobs (
                  id TEXT PRIMARY KEY, method TEXT NOT NULL, mode TEXT NOT NULL,
                  state TEXT NOT NULL, spec_cipher TEXT NOT NULL, report_cipher TEXT NOT NULL DEFAULT '',
                  created_at REAL NOT NULL, updated_at REAL NOT NULL, stop_requested INTEGER NOT NULL DEFAULT 0,
                  pid INTEGER, run_token TEXT NOT NULL DEFAULT '', error TEXT NOT NULL DEFAULT '');
                CREATE UNIQUE INDEX IF NOT EXISTS one_active_method ON jobs(method)
                  WHERE state IN ('queued','running','stopping');
                CREATE TABLE IF NOT EXISTS account_leases (account_id INTEGER PRIMARY KEY, job_id TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS events (id INTEGER PRIMARY KEY AUTOINCREMENT, job_id TEXT NOT NULL,
                  at REAL NOT NULL, payload_cipher TEXT NOT NULL);
                CREATE INDEX IF NOT EXISTS job_events ON events(job_id,id);
                CREATE TABLE IF NOT EXISTS artifacts (job_id TEXT NOT NULL, account_ref TEXT NOT NULL,
                  payload_cipher TEXT NOT NULL, PRIMARY KEY(job_id,account_ref));
                CREATE TABLE IF NOT EXISTS profiles (id TEXT PRIMARY KEY, payload_cipher TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS link_watches (
                  job_id TEXT NOT NULL, account_ref TEXT NOT NULL, generation TEXT NOT NULL,
                  target_cipher TEXT NOT NULL, state TEXT NOT NULL, payload_cipher TEXT NOT NULL,
                  created_at REAL NOT NULL, checked_at REAL NOT NULL DEFAULT 0, observed_at REAL NOT NULL DEFAULT 0,
                  next_check REAL NOT NULL DEFAULT 0, lease_until REAL NOT NULL DEFAULT 0, lease_token TEXT NOT NULL DEFAULT '',
                  PRIMARY KEY(job_id,account_ref));
                CREATE INDEX IF NOT EXISTS link_watch_due ON link_watches(next_check,lease_until);
            """)
            columns={row[1] for row in conn.execute("PRAGMA table_info(jobs)")}
            if "total" not in columns:
                conn.execute("ALTER TABLE jobs ADD COLUMN total INTEGER NOT NULL DEFAULT 0")
            if "summary_json" not in columns:
                conn.execute("ALTER TABLE jobs ADD COLUMN summary_json TEXT NOT NULL DEFAULT '{}'")
            if "source_task_id" not in columns:
                conn.execute("ALTER TABLE jobs ADD COLUMN source_task_id TEXT")
            conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS one_register_handoff ON jobs(source_task_id) WHERE source_task_id IS NOT NULL")

    @contextmanager
    def connect(self):
        conn = sqlite3.connect(self.path, timeout=30)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA busy_timeout=30000")
        try:
            yield conn
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
        finally:
            conn.close()

    def create(self, spec: dict) -> str:
        job_id = "protocol_" + uuid.uuid4().hex
        now = time.time()
        try:
            with self.connect() as conn:
                conn.execute("BEGIN IMMEDIATE")
                source=spec.get("source_task_id") or None
                if source:
                    existing=conn.execute("SELECT id FROM jobs WHERE source_task_id=?",(source,)).fetchone()
                    if existing:
                        return existing[0]
                total=min(len(spec["account_ids"]),spec.get("canary") or len(spec["account_ids"]))
                conn.execute("INSERT INTO jobs(id,method,mode,state,spec_cipher,created_at,updated_at,total,source_task_id) VALUES(?,?,?,'queued',?,?,?,?,?)",
                             (job_id,spec["method"],spec["mode"],secret_box.encrypt_json(spec),now,now,total,source))
                for account_id in spec["account_ids"]:
                    conn.execute("INSERT INTO account_leases VALUES(?,?)", (account_id,job_id))
        except sqlite3.IntegrityError as exc:
            raise ValueError("该方式已有运行任务，或所选账号被其他支付任务占用／等待对账") from exc
        return job_id

    def get(self, job_id: str, *, include_spec=False) -> dict:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
        if not row:
            raise KeyError(job_id)
        item = dict(row)
        spec = secret_box.decrypt_json(item.pop("spec_cipher"))
        item["total"] = min(len(spec["account_ids"]),spec.get("canary") or len(spec["account_ids"]))
        item["report"] = secret_box.decrypt_json(item.pop("report_cipher"))
        item.pop("run_token",None)
        item.pop("pid",None)
        if include_spec:
            item["spec"] = spec
        return item

    def list(self) -> list[dict]:
        with self.connect() as conn:
            rows=conn.execute("SELECT id,method,mode,state,total,created_at,updated_at,error,stop_requested,summary_json FROM jobs ORDER BY created_at DESC LIMIT 100").fetchall()
        return [{**{k:r[k] for k in r.keys() if k!="summary_json"},"report":json.loads(r["summary_json"])} for r in rows]

    def claim(self, job_id: str) -> str:
        token = uuid.uuid4().hex
        with self.connect() as conn:
            updated=conn.execute("UPDATE jobs SET state='running',run_token=?,updated_at=? WHERE id=? AND state='queued'",(token,time.time(),job_id)).rowcount
        if not updated:
            raise ValueError("任务已启动或已停止")
        return token

    def set_pid(self, job_id: str, token: str, pid: int):
        with self.connect() as conn:
            conn.execute("UPDATE jobs SET pid=? WHERE id=? AND run_token=?",(pid,job_id,token))

    def finish(self, job_id: str, state: str, report: dict, *, token: str, error=""):
        report = public_result(report)
        uncertain = any(r.get("requires_reconciliation") or r.get("status")=="unknown" for r in report.get("results",[]))
        if uncertain:
            state = "unknown"
        with self.connect() as conn:
            summary={k:report[k] for k in ("counts","canary_state") if k in report}
            updated=conn.execute("UPDATE jobs SET state=?,report_cipher=?,summary_json=?,updated_at=?,error=?,pid=NULL WHERE id=? AND run_token=? AND state IN ('running','stopping')",
                                (state,secret_box.encrypt_json(report),json.dumps(summary),time.time(),safe_text(error),job_id,token)).rowcount
            if updated and not uncertain and state not in {"interrupted","unknown"}:
                conn.execute("DELETE FROM account_leases WHERE job_id=?",(job_id,))

    def events(self, job_id: str, after: int=0, *, tail: bool=False) -> list[dict]:
        with self.connect() as conn:
            order="DESC" if tail and after==0 else "ASC"
            rows=conn.execute("SELECT id,at,payload_cipher FROM events WHERE job_id=? AND id>? ORDER BY id "+order+" LIMIT 500",(job_id,after)).fetchall()
        if order=="DESC":
            rows=list(reversed(rows))
        return [{"id":r["id"],"at":r["at"],**secret_box.decrypt_json(r["payload_cipher"])} for r in rows]

    def emit(self, job_id: str, payload: dict):
        allowed={k:payload[k] for k in ("stage","status","account_ref","method","operation","attempt","max_attempts","account_terminal","duration_ms","detail") if k in payload}
        allowed=public_result(allowed)
        with self.connect() as conn:
            conn.execute("INSERT INTO events(job_id,at,payload_cipher) VALUES(?,?,?)",(job_id,time.time(),secret_box.encrypt_json(allowed)))
            conn.execute("UPDATE jobs SET updated_at=? WHERE id=?",(time.time(),job_id))

    def save_artifact(self, job_id: str, ref: str, result: dict, *, monitor_proxy="", monitor_candidates=None):
        with self.connect() as conn:
            conn.execute("INSERT OR REPLACE INTO artifacts VALUES(?,?,?)",(job_id,ref,secret_box.encrypt_json(public_result(result))))
        self.register_link(job_id,ref,result,proxy=monitor_proxy,candidates=monitor_candidates)

    def artifacts(self, job_id: str) -> dict:
        with self.connect() as conn:
            rows=conn.execute("SELECT * FROM artifacts WHERE job_id=?",(job_id,)).fetchall()
        return {r["account_ref"]:secret_box.decrypt_json(r["payload_cipher"]) for r in rows}

    def interruption_report(self,job_id: str) -> dict:
        artifacts=self.artifacts(job_id)
        observed={}
        after=0
        while True:
            events=self.events(job_id,after)
            if not events:
                break
            after=events[-1]["id"]
            for event in events:
                ref=event.get("account_ref")
                if not ref:
                    continue
                item=observed.setdefault(ref,{"potential_effect":False,"terminal":False})
                if event.get("stage") in {"provider","adapter","payment_method","confirm","approve","poll","redirect","artifact"}:
                    item["potential_effect"]=True
                if event.get("account_terminal"):
                    item["terminal"]=True
        rows=[dict(value,account_ref=ref) for ref,value in artifacts.items()]
        for ref,item in observed.items():
            if ref in artifacts:
                continue
            if item["potential_effect"] and not item["terminal"]:
                rows.append({"account_ref":ref,"status":"unknown","ok":False,"requires_reconciliation":True,"side_effect_started":True,"retryable":False,"error_stage":"worker","error":"执行中断，需要核对官方账单"})
        return {"results":rows,"counts":{"reconciliation_required":sum(bool(r.get("requires_reconciliation")) for r in rows)}}

    def stop(self, job_id: str):
        self.get(job_id)
        with self.connect() as conn:
            conn.execute("UPDATE jobs SET stop_requested=1,state=CASE WHEN state='queued' THEN 'cancelled' ELSE 'stopping' END,updated_at=? WHERE id=? AND state IN ('queued','running')",(time.time(),job_id))
            conn.execute("DELETE FROM account_leases WHERE job_id=? AND EXISTS(SELECT 1 FROM jobs WHERE id=? AND state='cancelled')",(job_id,job_id))

    def stopped(self, job_id: str) -> bool:
        with self.connect() as conn:
            row=conn.execute("SELECT stop_requested FROM jobs WHERE id=?",(job_id,)).fetchone()
        return not row or bool(row[0])

    def resume(self, job_id: str):
        job=self.get(job_id,include_spec=True)
        if job["method"]=="blik" and job["mode"]=="extract":
            raise ValueError("BLIK 需要重新输入动态码创建新任务，不可复用已保存动态码续跑")
        if job["state"] in ACTIVE:
            raise ValueError("任务仍在执行")
        if job["state"] in {"unknown","interrupted"} or any(r.get("requires_reconciliation") or r.get("side_effect_started") and not r.get("ok") for r in job["report"].get("results",[])):
            raise ValueError("任务包含未知结果，须先核对官方账单；本任务禁止自动续跑")
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                conn.execute("UPDATE jobs SET state='queued',stop_requested=0,error='',updated_at=? WHERE id=? AND state NOT IN ('queued','running','stopping')",(time.time(),job_id))
                for account_id in job["spec"]["account_ids"]:
                    conn.execute("INSERT INTO account_leases(account_id,job_id) VALUES(?,?)",(account_id,job_id))
            except sqlite3.IntegrityError as exc:
                raise ValueError("方式或账号正被其他任务占用") from exc

    def recover_orphans(self):
        with self.connect() as conn:
            conn.execute("UPDATE jobs SET state='interrupted',error='服务已重启，请检查账单与报告后处理',pid=NULL WHERE state IN ('queued','running','stopping')")

    def record_reconciliation(self,job_id: str,resolution: str,evidence: str):
        job=self.get(job_id)
        if job["state"] not in {"unknown","interrupted"}:
            raise ValueError("仅未知或中断任务需要记录对账")
        report=job["report"]
        report["reconciliation"]={"resolution":resolution,"evidence":safe_text(evidence),"source":"manual","at":time.time(),"automatic_retry":False}
        with self.connect() as conn:
            updated=conn.execute("UPDATE jobs SET state='reconciled',report_cipher=?,updated_at=? WHERE id=? AND state IN ('unknown','interrupted')",(secret_box.encrypt_json(report),time.time(),job_id)).rowcount
            if not updated:
                raise ValueError("任务状态已变化，请刷新后重试")
            conn.execute("DELETE FROM account_leases WHERE job_id=?",(job_id,))

    def profile(self) -> dict:
        with self.connect() as conn:
            row=conn.execute("SELECT payload_cipher FROM profiles WHERE id='default'").fetchone()
        return secret_box.decrypt_json(row[0]) if row else {}

    def save_profile(self, value: dict):
        with self.connect() as conn:
            conn.execute("INSERT OR REPLACE INTO profiles VALUES('default',?)",(secret_box.encrypt_json(value),))


@lru_cache(maxsize=1)
def get_store() -> PaymentStore:
    return PaymentStore(Path(os.getenv("APP_RUNTIME_DIR",Path.cwd()/"runtime"))/"protocol-payments")
