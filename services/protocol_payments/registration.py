"""A single, durable payment-link handoff for successfully saved registrations.

Checkout itself detects the rail. Registration does not create a probe session
or retry a registration when a payment operation fails.
"""
from __future__ import annotations

import threading

from .runner import launch
from .store import get_store, safe_text


def prepare_auto_link() -> dict:
    from api.protocol_payments import Profile, ProtocolJobRequest, prepare_options

    store=get_store()
    request=ProtocolJobRequest(
        **Profile(**store.profile()).model_dump(), account_ids=[-1],
        method="upi", mode="extract", canary=0, concurrency=1, retries=0,
    )
    spec=prepare_options(request)
    if any(job["method"]=="upi" and job["state"] in {"queued","running","stopping"} for job in store.list()):
        raise ValueError("UPI 提链任务正在运行，请完成后再启动一键注册")
    spec.pop("account_ids")
    return spec


def extract_registered_links(task_id, account_ids, spec, control, update, log):
    """Keep registration counters independent of the payment-link outcome."""
    ids=list(dict.fromkeys(account_ids))
    base={"enabled":True,"method":"upi","total":len(ids)}
    if not ids or control.is_stop_requested():
        update({**base,"state":"cancelled" if control.is_stop_requested() else "skipped"})
        return
    job_id=""
    try:
        store=get_store()
        job_id=store.create({**spec,"account_ids":ids,"source_task_id":task_id})
        update({**base,"state":"queued","job_id":job_id})
        log(f"[提链] 已接入 {len(ids)} 个注册成功的账号，自动识别 Checkout 模式")
        worker=None
        if store.get(job_id)["state"]=="queued":
            worker=threading.Thread(target=launch,args=(job_id,),daemon=True)
            worker.start()
        previous=None
        while True:
            job=store.get(job_id)
            if control.is_stop_requested():
                store.stop(job_id)
            if job["state"]!=previous:
                update({**base,"state":job["state"],"job_id":job_id})
                previous=job["state"]
            if job["state"] not in {"queued","running","stopping"}:
                break
            if worker is None:
                threading.Event().wait(0.5)
            else:
                worker.join(timeout=0.5)
            if worker is not None and not worker.is_alive():
                # launch() always finalizes a claimed job. Do not silently
                # launch another Checkout after an unexpected launcher exit.
                job=store.get(job_id)
                if job["state"] in {"queued","running","stopping"}:
                    raise RuntimeError("提链执行进程已退出，请在协议支付页核对任务")
        rows=job["report"].get("results",[])
        ready=sum(bool(row.get("ok") and (row.get("url") or row.get("link") or row.get("instructions_url") or row.get("qr_data"))) for row in rows)
        modes=sorted({row["checkout_mode"] for row in rows if row.get("checkout_mode")})
        update({**base,"state":job["state"],"job_id":job_id,"ready":ready,
                "detected_modes":modes,"error":job.get("error","")})
        log(f"[提链] 本次生成 {ready}/{len(ids)} 个链接；状态 {job['state']}。注册成功的账号已保留")
    except Exception as exc:
        update({**base,"state":"failed","job_id":job_id,"error":safe_text(exc)})
        log(f"[提链] 未完成：{safe_text(exc)}；注册成功的账号已保留，可在协议支付页查看")
