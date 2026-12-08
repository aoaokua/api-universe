# -*- coding: utf-8 -*-
"""演示服务：只用 Python 标准库。前端边跑边拉轨迹，不做假动画。"""
import json, os, threading, time, urllib.request, uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs
import agent, runtime

BASE = os.path.dirname(os.path.abspath(__file__))
PORT = int(os.environ.get("DEMO_PORT", 8099))
CATALOG = agent.CATALOG
STATS = json.load(open(os.path.join(BASE, "catalog_stats.json"), encoding="utf-8"))

JOBS, JOB_LOCK = {}, threading.Lock()
LAST_JOB = {"id": None}
BUSY = threading.Lock()

EXAMPLES = [
    {"q": "帮我报销上周去上海的差旅，报销单里项目 P-8821 缺信息，该找谁补", "tag": "跨系统补数 + 审批"},
    {"q": "审批已经通过了，请把报销单提交并归档", "tag": "审批后继续（需先在上面那轮之后点同意）"},
    {"q": "这个月市场部的预算还剩多少，够不够报这笔 3380 的差旅", "tag": "纯查询（不写入）"},
    {"q": "给供应商付款前要核对哪些东西", "tag": "跨域咨询"},
]

SCENARIOS = [
    {"id": "normal", "name": "标准流程", "desc": "审批必须由人点同意，Agent 只催办不自批"},
    {"id": "auto_approve", "name": "自动通过", "desc": "模拟 D+1 审批通过，可无人值守跑完全链"},
    {"id": "reject", "name": "审批驳回", "desc": "D+1 被驳回，验证补偿与失败路径"},
    {"id": "timeout", "name": "接口超时", "desc": "ERP-B 首次 503，验证重试与换路"},
    {"id": "short_budget", "name": "预算不足", "desc": "可用额度不足，验证缺口识别"},
]


def ollama_ok():
    try:
        urllib.request.urlopen(agent.OLLAMA + "/api/tags", timeout=4).read()
        return True
    except Exception:
        return False


class Handler(BaseHTTPRequestHandler):
    server_version = "ApiUniverseDemo/1.0"

    def log_message(self, fmt, *args):
        pass

    def _send(self, code, obj=None, ctype="application/json", raw=None):
        body = raw if raw is not None else json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype + ("; charset=utf-8" if "text" in ctype or "json" in ctype else ""))
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _err(self, code, msg):
        self._send(code, {"ok": False, "error": msg})

    def do_GET(self):
        u = urlparse(self.path)
        q = parse_qs(u.query)
        p = u.path

        if p in ("/", "/index.html"):
            html = open(os.path.join(BASE, "ui.html"), encoding="utf-8").read().encode()
            return self._send(200, ctype="text/html", raw=html)

        if p == "/api/meta":
            return self._send(200, {
                "ok": True, "model": agent.MODEL, "ollama": agent.OLLAMA,
                "ollama_alive": ollama_ok(),
                "stats": STATS, "examples": EXAMPLES, "scenarios": SCENARIOS,
                "index": {"size": agent.RETRIEVER.N, "ready": agent.RETRIEVER.ready,
                          "embed_error": agent.RETRIEVER.embed_error},
                "domains": [{"name": k, "count": v,
                             "owner": _OWNER.get(k, "")} for k, v in STATS["by_domain"].items()],
                "platform_tools": agent.PLATFORM_TOOLS,
            })

        if p == "/api/catalog":
            kw = (q.get("q", [""])[0] or "").strip()
            dom = q.get("domain", [""])[0]
            limit = min(int(q.get("limit", ["40"])[0] or 40), 200)
            rows = CATALOG
            if dom:
                rows = [r for r in rows if r["domain_cn"] == dom]
            if kw:
                low = kw.lower()
                rows = [r for r in rows if low in (r["id"] + r["title"] + r["desc"] + r["object"]).lower()]
                # 标题/对象直接命中的排前面，避免"描述里提了一嘴"的接口把列表刷屏
                rows.sort(key=lambda r: (0 if low in (r["title"] + r["object"]).lower() else 1,
                                         0 if r["needs_human"] else 1, r["id"]))
            total = len(rows)
            items = [{k: r[k] for k in ("id", "title", "domain_cn", "risk", "needs_human",
                                        "method", "path", "sla_ms")} for r in rows[:limit]]
            return self._send(200, {"ok": True, "total": total, "count": len(items), "items": items})

        if p == "/api/interface":
            iid = q.get("id", [""])[0]
            r = agent.BY_ID.get(iid)
            if not r:
                return self._err(404, "接口不存在")
            return self._send(200, {"ok": True, "data": r})

        if p == "/api/last":
            jid = LAST_JOB["id"]
            with JOB_LOCK:
                j = JOBS.get(jid) if jid else None
                if not j or j["status"] != "done":
                    return self._send(200, {"ok": True, "job": None})
                return self._send(200, {"ok": True, "job": {
                    "status": j["status"], "steps": j["steps"], "result": j["result"],
                    "elapsed_ms": int((time.time() - j["t0"]) * 1000)}})

        if p == "/api/job":
            jid = q.get("id", [""])[0]
            with JOB_LOCK:
                j = JOBS.get(jid)
                if not j:
                    return self._err(404, "任务不存在")
                return self._send(200, {"ok": True, "status": j["status"], "steps": j["steps"],
                                        "result": j["result"], "error": j["error"],
                                        "elapsed_ms": int((time.time() - j["t0"]) * 1000)})

        if p == "/api/state":
            return self._send(200, {"ok": True, "state": runtime.snapshot()})

        if p == "/api/health":
            return self._send(200, {"ok": True, "ollama_alive": ollama_ok(), "busy": BUSY.locked()})

        return self._err(404, "未知路径")

    def do_POST(self):
        u = urlparse(self.path)
        n = int(self.headers.get("Content-Length") or 0)
        try:
            body = json.loads(self.rfile.read(n) or b"{}")
        except Exception:
            body = {}

        if u.path == "/api/ask":
            question = (body.get("question") or "").strip()
            if not question:
                return self._err(400, "问题不能为空")
            if BUSY.locked():
                return self._err(409, "上一个任务还在跑，等它结束再问（同一时刻只跑一条轨迹，避免状态串味）")
            jid = uuid.uuid4().hex[:12]
            with JOB_LOCK:
                JOBS[jid] = {"status": "running", "steps": [], "result": None, "error": None,
                             "t0": time.time(), "question": question}
                if len(JOBS) > 30:
                    for k in list(JOBS)[:10]:
                        JOBS.pop(k, None)

            def work():
                BUSY.acquire()
                out, err = None, None
                try:
                    out = agent.run(question, body.get("scenario", "normal"),
                                    body.get("mode", "llm"), reset=body.get("reset", True),
                                    on_step=lambda s: JOBS[jid]["steps"].append(s))
                except Exception as e:
                    err = e
                finally:
                    BUSY.release()          # 先松锁，再置终态：避免下一问刚看到 done 就撞上 409
                with JOB_LOCK:
                    if err is not None:
                        JOBS[jid].update({"status": "failed",
                                          "error": f"{type(err).__name__}: {err}"})
                    else:
                        JOBS[jid].update({"status": "done", "result": out,
                                          "steps": out["steps"]})
                        LAST_JOB["id"] = jid

            threading.Thread(target=work, daemon=True).start()
            return self._send(200, {"ok": True, "job_id": jid})

        if u.path == "/api/approve":
            d = body.get("decision")
            if d not in ("approved", "rejected"):
                return self._err(400, "decision 只能是 approved / rejected")
            r = runtime.set_approval(d)
            return self._send(200 if r.get("ok") else 400, r)

        if u.path == "/api/intervene":
            if BUSY.locked():
                return self._err(409, "模型正在跑这一轮，等它停下来再干预")
            jid = body.get("job_id") or LAST_JOB["id"]
            with JOB_LOCK:
                j = JOBS.get(jid)
            if not j:
                return self._err(400, "还没有可干预的轨迹")
            if j["status"] == "running":
                return self._err(409, "这轮还在跑")
            idx = int(body.get("step_idx", -1))
            steps = j["steps"]
            if not (0 <= idx < len(steps)):
                return self._err(400, "步序号越界")
            src = steps[idx]
            action = body.get("action")
            note = (body.get("note") or "").strip()
            tool = (body.get("tool") or src.get("tool") or "").strip()
            args = body.get("args")
            if args is None:
                args = src.get("args") or {}
            base = len(steps)

            if action == "skip":
                step = {"i": base, "kind": "think", "manual": True,
                        "title": "人工干预 · 跳过这一跳",
                        "body": note or ("人工判断这一步不必再跑，跳过 %s。" % (tool or "当前动作")),
                        "detail": ("跳过：%s" % tool) if tool else ""}
                with JOB_LOCK:
                    steps.insert(idx + 1, step)
                return self._send(200, {"ok": True, "step": step, "insert_at": idx + 1})

            if action not in ("retry", "rerun", "choose"):
                return self._err(400, "action 只能是 retry / rerun / choose / skip")
            meta = agent.BY_ID.get(tool)
            if not meta:
                return self._err(404, "目录里没有这个接口：%s" % tool)
            if not isinstance(args, dict):
                return self._err(400, "args 必须是对象")
            BUSY.acquire()
            try:
                res, ms, http = runtime.execute(meta, args)   # 这里要传契约对象，不是 id
            finally:
                BUSY.release()
            title = (("人工 · 原参数重试 " if action == "retry"
                      else "人工 · 改参重跑 " if action == "rerun"
                      else "人工 · 指定调用 ") + meta["title"])
            step = {"i": base, "kind": "call", "manual": True, "title": title,
                    "tool": tool, "method": meta["method"], "path": meta["path"],
                    "args": args, "result": res, "http": http, "ok": http < 400, "ms": ms,
                    "risk": meta["risk"], "human": meta["needs_human"]}
            with JOB_LOCK:
                steps.insert(idx + 1, step)
            return self._send(200, {"ok": True, "step": step, "insert_at": idx + 1})

        if u.path == "/api/reset":
            runtime.reset(body.get("scenario", "normal"))
            return self._send(200, {"ok": True, "state": runtime.snapshot()})

        return self._err(404, "未知路径")


def _domains():
    import gen_catalog
    return gen_catalog.DOMAINS


_OWNER = {d[1]: d[4] for d in _domains()}


if __name__ == "__main__":
    print(f"[demo] 启动：http://127.0.0.1:{PORT}  model={agent.MODEL}  ollama={agent.OLLAMA}")
    agent.RETRIEVER.build_index()   # 先把向量索引读起来，别让第一问等 30 秒
    print(f"[demo] 接口目录 {len(CATALOG)} 条，索引 {'就绪' if agent.RETRIEVER.ready else '未就绪'}")
    ThreadingHTTPServer(("127.0.0.1", PORT), Handler).serve_forever()
