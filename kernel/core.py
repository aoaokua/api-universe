"""编排内核 —— 只做四件事：过闸门、调执行器、记账、收尾校验。

不负责“下一步调哪个”（那是 Planner，可以是 4B 模型、可以是规则、可以是人），
也不负责“业务世界长什么样”（那是 Executor，demo 用内存模拟，生产用网关照 MCP/HTTP 挂）。

这样切的好处：换模型不动执行器，换企业不动内核，画布和复盘只认 trace。
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Protocol

from . import contracts as C
from . import trace as T


@dataclass
class ExecResult:
    ok: bool
    http: int
    ms: int
    data: dict | None = None


class Executor(Protocol):
    def execute(self, contract: dict, args: dict) -> ExecResult: ...


class PlannedAction:
    """Planner 的产出：要么调一个接口，要么直接收尾，要么认输。"""

    def __init__(self, kind: str, cid: str = "", args: dict | None = None, text: str = "",
                 reason: str = "", candidates: list | None = None):
        assert kind in ("call", "final", "giveup")
        self.kind, self.cid, self.args = kind, cid, args or {}
        self.text, self.reason, self.candidates = text, reason, candidates or []


class Planner(Protocol):
    def next_action(self, trace: dict, catalog: list[dict], state: dict) -> PlannedAction: ...


class Gate:
    """人工闸门。默认策略：审批类必问，写操作看 allow_write。
    生产上这里接的是待办系统（飞书审批/钉钉待办），不是弹窗。"""

    def __init__(self, allow_write: bool = True, asker: Callable[[dict, dict], bool] | None = None):
        self.allow_write = allow_write
        self.asker = asker or (lambda c, a: False)   # 没人接管就视为不放行

    def review(self, c: dict, args: dict) -> str:
        return C.gate_policy(c, allow_write=self.allow_write)

    def ask(self, c: dict, args: dict) -> bool:
        return bool(self.asker(c, args))


class Orchestrator:
    def __init__(self, catalog: list[dict], executor: Executor, planner: Planner | None = None,
                 gate: Gate | None = None, *, max_steps: int = 14,
                 ready: Callable[[dict], bool] | None = None, model: str = ""):
        self.catalog = catalog
        self.by_id = C.index(catalog)
        self.executor = executor
        self.planner = planner
        self.gate = gate or Gate()
        self.max_steps = max_steps
        self.ready = ready            # 收尾闸：模型说办完不算，得世界真到位
        self.model = model
        self._snapshot: Callable[[], dict] | None = None

    def bind_snapshot(self, fn: Callable[[], dict]) -> "Orchestrator":
        """把“查当前世界状态”的能力注入进来，收尾校验和复盘都要用。"""
        self._snapshot = fn
        return self

    # --- 单步：闸门 → 执行 → 记账，全在一个地方，避免策略散落 ---
    def call(self, trace: dict, cid: str, args: dict, *, reason: str = "") -> dict:
        c = self.by_id.get(cid)
        if not c:
            return T.append(trace, T.step("error", f"契约里没有 {cid}", summary="Planner 给了一个不存在的接口"))
        verdict = self.gate.review(c, args)
        if verdict == "deny":
            return T.append(trace, T.step("error", f"闸门拦下 {cid}",
                                          summary="当前策略不允许写操作", tool=cid))
        if verdict == "ask":
            approved = self.gate.ask(c, args)
            if not approved:
                s = T.append(trace, T.step("human", f"停在人工：{c['object']}·{c.get('action_cn', '')}",
                                           summary="需要人点同意，Agent 不代批"))
                self._pending = {"contract": c, "args": args, "trace": trace, "step": s}
                return s
        t0 = __import__("time").time()
        res = self.executor.execute(c, args)
        ms = res.ms or int((__import__("time").time() - t0) * 1000)
        s = T.append(trace, T.call_step(c["id"], c["method"], c["path"], args, res.http, res.ok,
                                        ms=ms, risk=c["risk"], needs_human=bool(c.get("needs_human")),
                                        title=c["title"], summary=(c.get("desc") or "")[:80],
                                        result=res.data))
        if reason:
            s["reason"] = reason
        return s

    # --- 主循环：谁决定下一步交给 Planner，内核只保证顺序、上限、校验 ---
    def run(self, goal: str, *, mode: str = "llm", policy: dict | None = None) -> dict:
        tr = T.new_trace(goal, mode=mode, model=self.model, policy=policy or {})
        T.append(tr, T.step("route", "意图路由", summary="开始编排"))
        if not self.planner:
            T.append(tr, T.step("error", "没有 Planner", summary="内核不替你做决策"))
            return T.finish(tr, world=self._world())

        for _ in range(self.max_steps):
            state = self._world()
            act = self.planner.next_action(tr, self.catalog, state)
            if act.kind == "final":
                T.append(tr, T.step("final", "收尾", summary=act.text, thought=act.reason))
                if self.ready and not self.ready(state):
                    T.append(tr, T.step("error", "收尾未过闸", summary="世界状态没到位，打回继续"))
                    continue
                break
            if act.kind == "giveup":
                T.append(tr, T.step("error", "放弃", summary=act.text))
                break
            if act.candidates:
                T.append(tr, T.step("retrieve", "召回候选", summary=f"{len(act.candidates)} 个",
                                    items=act.candidates))
            if act.cid:
                T.append(tr, T.step("think", "决策", summary=act.reason, detail=act.cid))
                self.call(tr, act.cid, act.args, reason=act.reason)
                if getattr(self, "_pending", None):
                    break                      # 停在人工，等外部 approve 后再续
        return T.finish(tr, world=self._world())

    # --- 人点同意之后续跑：不重建世界，只接着走 ---
    def resume(self, trace: dict, approved: bool) -> dict:
        pend = getattr(self, "_pending", None)
        if not pend:
            return trace
        c, args = pend["contract"], pend["args"]
        self._pending = None
        if approved:
            res = self.executor.execute(c, args)
            T.append(trace, T.call_step(c["id"], c["method"], c["path"], args, res.http, res.ok,
                                        ms=res.ms, risk=c["risk"], needs_human=True,
                                        title=c["title"] + "（人工放行）", result=res.data))
        else:
            T.append(trace, T.step("manual", "人工驳回", summary="审批人拒绝，进入补偿路径"))
        return T.finish(trace, world=self._world())

    def _world(self) -> dict:
        return self._snapshot() if self._snapshot else {}
