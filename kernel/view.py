"""观测层适配 —— 一份 trace 同时喂画布与复盘。

画布（ui.html）吃的是扁平 step 列表，字段名是历史遗留的短名（i/body/cands）。
这里只做字段映射，不改画布：以后画布升级或换前端，改这一处就够，内核不动。
"""
from __future__ import annotations

from . import trace as T


def to_view(trace: dict) -> dict:
    steps = []
    for n, s in enumerate(trace.get("steps") or []):
        v = {
            "i": n,
            "seq": s.get("seq", n + 1),
            "kind": s.get("kind"),
            "title": s.get("title") or "",
            "body": s.get("summary") or "",
            "edge": T.edge_of(s),
            "at_ms": s.get("at_ms", 0),
        }
        if s.get("kind") == "call":
            v.update({"tool": s.get("tool"), "method": s.get("method"), "path": s.get("path"),
                      "args": s.get("args") or {}, "http": s.get("http"), "ms": s.get("ms"),
                      "ok": s.get("ok"), "risk": s.get("risk"), "human": bool(s.get("human"))})
        for src, dst in (("items", "cands"), ("candidates", "cands"),
                         ("detail", "detail"), ("thought", "thought"),
                         ("result", "result"), ("reason", "note")):
            if s.get(src) is not None and dst not in v:
                v[dst] = s[src]
        steps.append(v)
    return {"goal": trace.get("goal"), "mode": trace.get("mode"), "model": trace.get("model"),
            "elapsed_ms": trace.get("elapsed_ms"), "stats": trace.get("stats") or {},
            "steps": steps, "retro": trace.get("retro"), "world": trace.get("world")}
