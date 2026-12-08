"""契约层 —— 产品线真正的资产在这儿，不在画布。

一个“企业能力”被描述成一张契约卡：能不能写、谁批、要什么参数、失败怎么补、多久算超时。
编排内核只读契约，不认识具体 ERP；换一家企业，换的是这份目录，不是代码。

字段口径（与 catalog.json 一致，也是对外承诺）：
    id            全局唯一，形如 域.对象.动作
    object/action 中文对象与动作，画布和复盘都用这两个词说话
    method/path   HTTP 契约（真实网关照这个挂）
    risk          read | write | approve —— 决定闸门策略
    needs_human   true 表示这一步必须人来点（审批类）
    idempotent    重放是否安全，决定断点能不能自动重试
    params        JSON Schema 子集：properties + required
    returns/sla_ms/compensation/owner/version
"""
from __future__ import annotations

import json
from pathlib import Path

REQUIRED_FIELDS = ("id", "object", "action", "title", "method", "path",
                   "risk", "needs_human", "idempotent", "params")
RISKS = {"read", "write", "approve"}


def load(path: str | Path) -> list[dict]:
    p = Path(path)
    data = json.loads(p.read_text(encoding="utf-8"))
    if isinstance(data, dict):
        data = list(data.values())
    return data


def index(catalog: list[dict]) -> dict[str, dict]:
    return {c["id"]: c for c in catalog}


def validate(catalog: list[dict]) -> list[str]:
    """返回问题清单。任何一条不过，就不该被编排内核加载。"""
    errs, ids = [], set()
    for i, c in enumerate(catalog):
        tag = c.get("id") or f"#{i}"
        for f in REQUIRED_FIELDS:
            if c.get(f) is None:
                errs.append(f"{tag} 缺字段 {f}")
        if c.get("id") in ids:
            errs.append(f"{tag} id 重复")
        ids.add(c.get("id"))
        if c.get("risk") not in RISKS:
            errs.append(f"{tag} risk 非法: {c.get('risk')}")
        if c.get("method") not in ("GET", "POST", "PUT", "PATCH", "DELETE"):
            errs.append(f"{tag} method 非法: {c.get('method')}")
        params = c.get("params") or {}
        req = params.get("required") or []
        props = params.get("properties") or {}
        for r in req:
            if r not in props:
                errs.append(f"{tag} required 里的 {r} 不在 properties")
        # 审批类必须有人确认，这是硬约束，不靠提示词
        if c.get("risk") == "approve" and not c.get("needs_human"):
            errs.append(f"{tag} approve 类必须 needs_human=true")
        # read 允许 POST：复杂查询/校验/对账/算价在企业接口里普遍走 body（本目录 1000 条里有 202 条）
        if c.get("risk") == "write" and c.get("method") == "GET":
            errs.append(f"{tag} write 类不该是 GET")
    return errs


def brief(c: dict, with_params: bool = False) -> str:
    """给模型看的一行；参数能省则省，别把 1000 个 schema 塞进上下文。"""
    line = f"{c['id']} | {c['object']}·{c['action_cn'] or c['action']} | {c['risk']}"
    if c.get("needs_human"):
        line += " | 需人工"
    line += f" | {c['sla_ms']}ms"
    if with_params:
        req = (c.get("params") or {}).get("required") or []
        line += f" | 必填: {','.join(req) or '-'}"
    return line


def gate_policy(c: dict, *, allow_write: bool = True) -> str:
    """这一步在闸门眼里算什么：pass / ask / deny。策略集中在一处，别散在各处 if。"""
    if c.get("needs_human") or c.get("risk") == "approve":
        return "ask"
    if c.get("risk") == "write" and not allow_write:
        return "deny"
    return "pass"
