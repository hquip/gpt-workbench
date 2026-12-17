from __future__ import annotations

import base64
import os
from pathlib import Path
import sys
import threading

from .catalog import VENDOR_ROOT, method_definition
from .store import get_store, safe_text, public_result
from .bridge import AccountBridge


def runtime_config(spec: dict, store) -> dict:
    definition=method_definition(spec["method"])
    method=spec["method"]
    config={
        "chatgpt":{"auth_base_url":"https://auth.openai.com","chat_base_url":"https://chatgpt.com"},
        "runtime":{"directory":str(store.root/"engine"/method)},
        "output":{"directory":str(store.root/"session-output-disabled")},
        "proxy":{"pool":[]},
        "protocol_payments":{
            "reference_root":str(VENDOR_ROOT/"services/protocol-payment"),
            "enabled_methods":[method],
            "batch":{"pause_on_canary_failure":True,"method_workers":{method:spec["concurrency"]}},
            "methods":{method:{"checkout_proxy_pool":spec["checkout_pool"],"approve_proxy_pool":spec["approve_pool"]}},
        },
    }
    if definition["release_tier"]=="canary":
        config["protocol_payments"]["canary_enabled"]=True
    return config


def artifact_data(result: dict, root: Path) -> dict:
    result=public_result(result)
    path=result.pop("qr_path",None)
    if path:
        candidate=Path(path).resolve()
        allowed=(root.resolve(),VENDOR_ROOT.resolve())
        if candidate.is_file() and any(candidate.is_relative_to(p) for p in allowed) and candidate.stat().st_size<2_000_000 and candidate.suffix.lower() in {".png",".jpg",".jpeg",".webp"}:
            kind="jpeg" if candidate.suffix.lower() in {".jpg",".jpeg"} else candidate.suffix.lower()[1:]
            result["qr_data"]="data:image/"+kind+";base64,"+base64.b64encode(candidate.read_bytes()).decode()
    return result


def payment_options(spec: dict) -> dict:
    return {"checkout_proxy_pool":spec["checkout_pool"],"approve_proxy_pool":spec["approve_pool"],
            "checkout_country":spec["checkout_country"],"approve_country":spec["approve_country"],
            "target_country":spec["billing_country"],"timeout_seconds":spec["timeout_seconds"],
            "stage_proxy_countries":{"auth_gate":spec["checkout_country"],"checkout":spec["checkout_country"],"approve":spec["approve_country"]},
            **({"blik_code":spec["blik_code"]} if spec.get("blik_code") else {})}


def run(job_id: str, token: str, resume: bool=False):
    store=get_store()
    job=store.get(job_id,include_spec=True)
    spec=job["spec"]
    config=runtime_config(spec,store)
    os.environ["GPT_REGISTER_CONFIG_DIR"]=str(store.root/"vendor-config")
    sys.path.insert(0,str(VENDOR_ROOT))
    import sms_tool.config as upstream_config
    bound=upstream_config.RuntimeConfig.from_mapping(config,validate=True)
    # One process per batch makes this default available to upstream executor
    # threads without leaking request configuration into another web request.
    upstream_config.default_runtime_config=lambda:bound
    bridge=AccountBridge(spec["account_ids"],store,job_id)
    batch=bridge.install()
    original_write=batch._write_checkpoint
    def normalize_terminals(report):
        from sms_tool.payment_contracts import PaymentResult
        for row in report.get("results",[]):
            if not row.get("authenticated") and not row.get("attempted") and not row.get("error_stage"):
                row["error_stage"]="auth_gate"
            if str(row.get("decision") or "").startswith("matrix_"):
                row["error_stage"]="validation"
            if row.get("decision")=="cancelled":
                row.update(status="cancelled",retryable=False,error_stage="auth_gate")
            normalized=PaymentResult.from_mapping(row).to_dict()
            row.update({k:normalized[k] for k in ("status","retryable","requires_reconciliation","side_effect_started","error_stage")})
        return report
    def write_checkpoint(path,report):
        original_write(path,normalize_terminals(report))
    batch._write_checkpoint=write_checkpoint
    from core.db import AccountModel,engine
    from sqlmodel import Session,select
    with Session(engine) as session:
        rows=session.exec(select(AccountModel).where(AccountModel.id.in_(spec["account_ids"]),AccountModel.platform=="chatgpt")).all()
        by_id={r.id:r.email for r in rows}
    emails=[by_id[i] for i in spec["account_ids"] if i in by_id]
    if len(emails)!=len(spec["account_ids"]):
        raise ValueError("所选账号已删除或不再属于 ChatGPT")
    original_generate=batch.generate_payment_link
    evidence={}
    evidence_lock=threading.Lock()
    def generate(**kwargs):
        result=original_generate(**kwargs)
        operation=str(kwargs.get("operation_id") or "")
        ref=operation.split(':',1)[-1]
        result_data=dict(result or {})
        store.save_artifact(job_id,ref,artifact_data(result_data,store.root),
            monitor_proxy=str(result_data.get("provider_proxy") or kwargs.get("provider_proxy") or kwargs.get("proxy") or ""),
            monitor_candidates=spec.get("checkout_pool"))
        # Saving the account-list shortcut is secondary to the durable artifact.
        # A local shortcut failure must never cause another Checkout attempt.
        try:
            bridge.persist_link(ref,result_data)
        except Exception:
            store.emit(job_id,{"stage":"artifact","account_ref":ref,"status":"warning","detail":"链接已保存；账号列表快捷链接更新失败，请在本任务查看"})
        return result
    batch.generate_payment_link=generate
    def progress(event):
        store.emit(job_id,event)
        ref=event.get("account_ref")
        if ref and event.get("stage")=="approve" and event.get("status") in {"completed","succeeded","success"}:
            with evidence_lock:
                evidence.setdefault(ref,{})["approve_confirmed"]=True
    kwargs=payment_options(spec)
    report=batch.run_payment_batch(emails,payment_method=spec["method"],workers=spec["concurrency"],batch_id=job_id,
        payment_kwargs=kwargs,jit_refresh=spec["recover_auth"],probe_only=spec["mode"]=="probe",matrix=spec["matrix"],
        canary=spec["canary"],retries=spec["retries"],timeout=spec["timeout_seconds"],progress=progress,resume_checkpoint=resume)
    artifacts=store.artifacts(job_id)
    definition=method_definition(spec["method"])
    normalize_terminals(report)
    for row in report.get("results",[]):
        artifact=artifacts.get(row.get("account_ref"),{})
        observed=row.get("payment_method_types") or artifact.get("payment_method_types")
        if isinstance(row.get("method_available"),bool):
            row["method_visible"]=row["method_available"]
        elif isinstance(observed,list):
            row["method_visible"]=definition["stripe_type"] in observed
        if evidence.get(row.get("account_ref"),{}).get("approve_confirmed"):
            row["approve_confirmed"]=True
        for key in ("url","link","instructions_url","hosted_instructions_url","qr_data","checkout_session_id","checkout_mode","execution_mode","operation_id","requires_reconciliation","side_effect_started"):
            if key in artifact:
                row[key]=artifact[key]
        if row.get("decision")=="cancelled":
            row.update(status="cancelled",retryable=False,error_stage="auth_gate")
        else:
            from sms_tool.payment_contracts import PaymentResult
            normalized=PaymentResult.from_mapping(row).to_dict()
            row.update({k:normalized[k] for k in ("status","retryable","requires_reconciliation","side_effect_started","error_stage")})
    counts=report.setdefault("counts",{})
    results=report.get("results",[])
    counts.update(at_200=sum(bool(r.get("authenticated")) for r in results),
                  method_visible=sum(r.get("method_visible") is True for r in results),
                  method_visibility_unknown=sum("method_visible" not in r for r in results),
                  approve_confirmed=sum(r.get("approve_confirmed") is True for r in results),
                  reconciliation_required=sum(bool(r.get("requires_reconciliation")) for r in results))
    state="cancelled" if store.stopped(job_id) else "finished"
    if report.get("canary_state",{}).get("paused"):
        state="paused"
    store.finish(job_id,state,report,token=token)


def main():
    job_id,token=sys.argv[1:3]
    store=get_store()
    try:
        run(job_id,token,"--resume" in sys.argv[3:])
    except BaseException as exc:
        report=store.interruption_report(job_id)
        store.finish(job_id,"cancelled" if isinstance(exc,KeyboardInterrupt) else "failed",report,token=token,error=safe_text(exc))
        return 1
    return 0


if __name__=="__main__":
    raise SystemExit(main())
