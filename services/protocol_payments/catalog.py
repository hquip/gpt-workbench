from __future__ import annotations

import json
from pathlib import Path

VENDOR_ROOT = Path(__file__).resolve().parents[2] / "vendor" / "gpt_register_tool"
REVISION = "98b68e81c561bc7ec0b500eec3f274a4c8809935"


def catalog() -> dict:
    data = json.loads((VENDOR_ROOT / "payment_methods.json").read_text(encoding="utf-8"))
    for method in data["methods"]:
        method.setdefault("release_tier", "production")
        method["available"] = method["release_tier"] != "offline" and method.get("batch_enabled", True)
        if method["id"] == "upi":
            # The native UPI engine validates all three stage exits against
            # checkout_country. Do not inherit PayPal's JP/TR approval list.
            method["approve_countries"] = [{"code": "IN", "label": "印度 IN"}]
        method["execution_note"] = {
            "production": "已接入协议执行器，结果以本次账号与支付渠道返回为准",
            "canary": "试验功能，执行时必须设置试探批次数量",
            "offline": "上游已停用执行；可单独检查支付资格",
        }[method["release_tier"]]
    data["revision"] = REVISION
    return data


def method_definition(name: str) -> dict:
    for item in catalog()["methods"]:
        if item["id"] == name:
            return item
    raise ValueError("不支持的支付方式")
