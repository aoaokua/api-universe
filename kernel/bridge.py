"""桥接层 —— 让现有编排实现（agent.py）的产物进入内核的 trace 合同。

现状：agent.py 的 run() 已经是一套跑得通的编排（召回→决策→调用→闸门→收尾），
它吐的是“画布用的扁平 step”。v0.3 才把这套决策收进 Planner；
在那之前，先用这里把它的产物标准化，服务壳就能对外提供稳定的 trace。

这一层不许偷偷改语义：字段照抄，只翻译名字，翻译不了的写 None。
"""
from __future__ import annotations

from . import trace as T


def from_agent(out: dict, *, goal: str | None = None, policy: dict | None = None,
               trace_id: str | None = None) -> dict:
    if not isinstance(out, dict):
        raise TypeError("out 必须是 agent.run 的返回值")
    tr = T.new_trace(goal or out.get("question") or "", mode=out.get("mode") or "llm",
                     model=out.get("model") or "", policy=policy or {})
    if trace_id:
        tr["trace_id"] = trace_id        # 服务壳的 job id 与落盘文件名必须是同一个
    tr["policy"].setdefault("scenario", out.get("scenario"))
    for s in out.get("steps") or []:
        k = s.get("kind")
        if k == "call":
            st = T.call_step(
                s.get("tool") or "", s.get("method") or "", s.get("path") or "",
                s.get("args") or {}, int(s.get("http") or 0), bool(s.get("ok")),
                ms=int(s.get("ms") or 0), risk=s.get("risk") or "read",
                needs_human=bool(s.get("human")), title=s.get("title") or "",
                summary=s.get("body") or "", result=s.get("result"))
        else:
            st = T.step(k if k in T.KINDS else "think", s.get("title") or "",
                        summary=s.get("body") or "")
        if s.get("detail"):
            st["detail"] = s["detail"]
        if s.get("thought"):
            st["thought"] = s["thought"]
        if s.get("cands"):
            st["items"] = s["cands"]
        if s.get("note"):
            st["note"] = s["note"]
        if s.get("manual"):
            st["manual"] = True
        T.append(tr, st)

    astats = out.get("stats") or {}
    st = tr["stats"]
    st["prompt_tokens"] = int(astats.get("prompt_tokens") or 0)
    st["out_tokens"] = int(astats.get("out_tokens") or 0)
    T.finish(tr, world=out.get("state"), retro=out.get("retro"))
    return tr


def to_agent_step(trace: dict, seq: int) -> dict | None:
    """反向：从 trace 取一步，还原成画布/干预接口认的字段（干预要用）。"""
    for s in trace.get("steps") or []:
        if s.get("seq") == seq:
            v = {"i": seq - 1, "kind": s.get("kind"), "title": s.get("title") or "",
                 "body": s.get("summary") or ""}
            for k in ("tool", "method", "path", "args", "http", "ms", "ok", "risk", "human",
                      "detail", "thought", "note"):
                if s.get(k) is not None:
                    v[k] = s[k]
            if s.get("items"):
                v["cands"] = s["items"]
            return v
    return None
