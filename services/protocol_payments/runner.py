from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from .store import get_store, safe_text


def launch(job_id: str, resume: bool=False):
    store=get_store()
    try:
        token=store.claim(job_id)
    except ValueError:
        return
    try:
        command=[sys.executable,"-m","services.protocol_payments.worker",job_id,token]
        if resume:
            command.append("--resume")
        child=subprocess.Popen(command,cwd=Path(__file__).resolve().parents[2],env=os.environ.copy(),
                               stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,
                               creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
        store.set_pid(job_id,token,child.pid)
        code=child.wait()
        if store.get(job_id)["state"] in {"running","stopping"}:
            # A hard process/container failure has no trustworthy outcome. A
            # fresh API request must not silently repeat its payment calls.
            store.finish(job_id,"failed",store.interruption_report(job_id),token=token,error=f"进程退出：{code}")
    except Exception as exc:
        store.finish(job_id,"failed",{},token=token,error=safe_text(exc))
