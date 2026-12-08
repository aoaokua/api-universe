"""Trace Schema —— 编排内核唯一对外的“合同”。

任何执行器（demo 的企业世界、星期五的元工具、真实 MCP/HTTP 网关）只要吐出这个结构，
就能上画布、能被人干预、能在结束时自评。反过来，画布和复盘只认这个结构，不认谁产的。

约定三条：
1. 只追加，不改历史 step（人工干预也是“新增一个 step”，不是回写旧的）。
2. 每个 step 必须能落成画布上的一条边：edge ∈ ok/fail/run/wait/end。
3. 缺字段一律 None，不要用空字符串假装有值 —— 复盘会按 None 判事实。
"""
from __future__ import annotations

import time
import uuid

KINDS = {
    "route",     # 意图路由：判业务域 / 判 read|write
    "retrieve",  # 召回候选（items 带分数）
    "think",     # 决策：为什么这一步
    "call",      # 真调一个接口
    "human",     # 停在人工闸门
    "manual",    # 人工干预产生的补充动作
    "final",     # 收尾结论
    "error",     # 编排层异常
}
EDGES = {"ok", "fail", "run", "wait", "end"}
RISKS = {"read", "write", "approve"}


def new_trace(goal: str, *, mode: str = "llm", model: str = "", policy: dict | None = None) -> dict:
    return {
        "trace_id": "TRC-" + uuid.uuid4().hex[:8].upper(),
        "goal": goal,
        "mode": mode,
        "model": model,
        "created_at": time.time(),
        "elapsed_ms": 0,
        "policy": policy or {},
        "steps": [],
        "stats": {"calls": 0, "read": 0, "write": 0, "errors": 0,
                  "prompt_tokens": 0, "out_tokens": 0},
        "world": None,
        "retro": None,
    }


def step(kind: str, title: str, *, summary: str = "", **extra) -> dict:
    """造一个 step。call 类必须有 tool/method/path/args，缺了校验会报。"""
    if kind not in KINDS:
        raise ValueError(f"未知 kind: {kind}")
    s = {"seq": 0, "kind": kind, "title": title, "summary": summary, "at_ms": 0}
    s.update({k: v for k, v in extra.items() if v is not None})
    return s


def call_step(tool: str, method: str, path: str, args: dict, http: int, ok: bool,
              *, ms: int = 0, risk: str = "read", needs_human: bool = False,
              title: str = "", summary: str = "", result: dict | None = None) -> dict:
    if risk not in RISKS:
        raise ValueError(f"未知 risk: {risk}")
    return step("call", title or tool, summary=summary, tool=tool, method=method, path=path,
                args=args, http=http, ok=ok, ms=ms, risk=risk, human=needs_human,
                result=result)


def edge_of(s: dict) -> str:
    """一个 step 在画布上对应哪种边。人工/等待优先，其次看成败。"""
    k = s.get("kind")
    if k == "final":
        return "end"
    if k == "human":
        return "wait"
    if k == "call":
        return "ok" if s.get("ok") else "fail"
    if k in ("think", "retrieve", "route", "manual"):
        return "ok"
    return "run"


def append(trace: dict, s: dict) -> dict:
    s = dict(s)
    s["seq"] = len(trace["steps"]) + 1
    s["at_ms"] = int((time.time() - trace["created_at"]) * 1000)
    trace["steps"].append(s)
    st = trace["stats"]
    if s.get("kind") == "call":
        st["calls"] += 1
        st["read" if s.get("risk") == "read" else "write"] += 1
        if not s.get("ok"):
            st["errors"] += 1
    return s


def finish(trace: dict, *, world: dict | None = None, retro: dict | None = None) -> dict:
    trace["elapsed_ms"] = int((time.time() - trace["created_at"]) * 1000)
    if world is not None:
        trace["world"] = world
    if retro is not None:
        trace["retro"] = retro
    return trace


def validate(trace: dict) -> list[str]:
    """返回问题清单，空表示合格。给回归用，也给接入方自检用。"""
    errs = []
    for k in ("trace_id", "goal", "steps", "stats"):
        if k not in trace:
            errs.append(f"缺字段 {k}")
    if not isinstance(trace.get("steps"), list):
        errs.append("steps 必须是列表")
    for i, s in enumerate(trace.get("steps") or []):
        if s.get("kind") not in KINDS:
            errs.append(f"step[{i}] kind 非法: {s.get('kind')}")
        if s.get("kind") == "call":
            for f in ("tool", "method", "path", "args", "http", "ok"):
                if s.get(f) is None:
                    errs.append(f"step[{i}] call 缺 {f}")
            if s.get("risk") not in RISKS:
                errs.append(f"step[{i}] risk 非法: {s.get('risk')}")
        if edge_of(s) not in EDGES:
            errs.append(f"step[{i}] edge 非法")
    r = trace.get("retro")
    if r is not None:
        for k in ("done", "issues", "fixes", "todo"):
            if not isinstance(r.get(k), list):
                errs.append(f"retro.{k} 必须是列表")
        if r.get("source") not in ("model", "rule", None):
            errs.append(f"retro.source 非法: {r.get('source')}")
    return errs
