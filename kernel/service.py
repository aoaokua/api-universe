"""kernel 服务壳 —— 把编排能力暴露成稳定接口，并把每次执行落成可审计的 trace 文件。

四个接口就够用：
    POST /k/run        {goal, scenario?}      → {trace_id}       起一条轨迹（后台跑）
    GET  /k/trace/{id}                        → {status, trace, view}
    POST /k/approve    {trace_id, decision}   → {trace_id, parent}  人点完，续跑成新轨迹
    GET  /k/traces?limit=                      → 最近轨迹清单
另附 /k/health、/k/contracts（能力发现）。

为什么 approve 另起一条 trace：只追加不改写——原始轨迹是"人批之前"的事实，
批完的续跑是另一段事实，用 parent 串起来，审计才站得住。

启动：set KP_PORT=8010 && python -m kernel.service
"""
from __future__ import annotations

import json
import os
import sys
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE)

import agent                      # noqa: E402  现有编排实现（Planner 的当前形态）
import runtime                    # noqa: E402  演示世界
from kernel import bridge, contracts, discover, ingest, ledger, spec, trace as T, view   # noqa: E402
from kernel.llm import ModelGateway   # noqa: E402

PORT = int(os.environ.get("KP_PORT", "8010"))
TRACE_DIR = os.path.join(BASE, "traces")
REGISTRY = os.path.join(BASE, "registry.json")
SEED_V2 = os.path.join(BASE, "catalog_v2.json")
SEED = os.path.join(BASE, "catalog.json")
ASSETS_F = os.path.join(BASE, "assets.json")
TOMB = os.path.join(BASE, "deleted.json")
UI_F = os.path.join(BASE, "kernel", "ui.html")
GW = ModelGateway()
RUNS: dict[str, dict] = {}
BUSY = threading.Lock()
LOCK = threading.Lock()
SCAN_LOCK = threading.Lock()


def seed_catalog() -> list[dict]:
    """种子目录：有 v2 用 v2（参数格式已补全），否则把原目录升级一遍。"""
    if os.path.exists(SEED_V2):
        return contracts.load(SEED_V2)
    return [spec.upgrade(c) for c in contracts.load(SEED)]


def registry() -> list[dict]:
    return contracts.load(REGISTRY) if os.path.exists(REGISTRY) else []


def tombstones() -> list[str]:
    """下线的契约（软删）：不动物理目录文件，单独记一张墓碑表，可恢复。"""
    if not os.path.exists(TOMB):
        return []
    try:
        with open(TOMB, encoding="utf-8") as f:
            return [str(x) for x in (json.load(f).get("ids") or [])]
    except Exception:
        return []


def save_tombstones(ids: list[str]) -> None:
    with open(TOMB, "w", encoding="utf-8") as f:
        json.dump({"ids": sorted(set(ids)), "at": time.strftime("%Y-%m-%d %H:%M:%S")},
                  f, ensure_ascii=False, indent=1)


def pick_ids(body: dict) -> list[str]:
    """按 ids / prefix / domain / source 选契约，给删除与恢复共用。"""
    cat = merged_catalog(include_deleted=True)
    ids = [str(x) for x in (body.get("ids") or [])]
    prefix = (body.get("prefix") or "").strip()
    domain = (body.get("domain") or "").strip()
    if prefix or domain:
        ids += [c["id"] for c in cat
                if (prefix and c["id"].startswith(prefix))
                or (domain and (c.get("domain") == domain or c["id"].startswith(domain + ".")))]
    return sorted(set(ids))


def tomb_hit(want: list[str], exists: set[str]) -> list[str]:
    """精确 id 不在时按「前缀 + _hash」兜底（id 撞车时加过后缀）。"""
    return sorted({w for w in want if w in exists} |
                  {c for c in exists for w in want if c.startswith(w + "_")})


def merged_catalog(include_deleted: bool = False) -> list[dict]:
    cat = ingest.merge(seed_catalog(), registry())[0]
    if include_deleted:
        return cat
    dead = set(tombstones())
    return [c for c in cat if c["id"] not in dead]


def load_assets() -> list[dict]:
    if not os.path.exists(ASSETS_F):
        return []
    try:
        with open(ASSETS_F, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return []


def save_assets(items: list[dict]) -> None:
    with open(ASSETS_F, "w", encoding="utf-8") as f:
        json.dump(items, f, ensure_ascii=False, indent=1)


def self_openapi() -> dict:
    """内核自描述：让别人（和扫描器）能发现我们自己的接口。"""
    rbk = {"type": "object", "required": ["goal"],
           "properties": {"goal": {"type": "string", "example": "把 CLM-2026-1208 核销掉"},
                          "scenario": {"type": "string", "enum": ["normal", "auto_approve", "timeout"], "example": "normal"},
                          "mode": {"type": "string", "example": "llm"}}}
    return {
        "openapi": "3.0.1",
        "info": {"title": "kernel 编排服务", "version": "0.2.1",
                 "description": "契约目录 + 编排 + 人工闸门 + 资产发现"},
        "servers": [{"url": f"http://127.0.0.1:{PORT}"}],
        "paths": {
            "/k/run": {"post": {"tags": ["run"], "operationId": "startRun",
                                "summary": "起一条编排轨迹",
                                "requestBody": {"required": True, "content": {"application/json": {"schema": rbk}}}}},
            "/k/trace/{id}": {"get": {"tags": ["run"], "operationId": "getTrace",
                                      "summary": "取一条轨迹",
                                      "parameters": [{"name": "id", "in": "path", "required": True,
                                                      "schema": {"type": "string"}}]}},
            "/k/approve": {"post": {"tags": ["run"], "operationId": "approveRun",
                                    "summary": "人工放行后续跑",
                                    "requestBody": {"required": True, "content": {"application/json": {"schema": {
                                        "type": "object", "required": ["trace_id", "decision"],
                                        "properties": {"trace_id": {"type": "string"},
                                                       "decision": {"type": "string", "enum": ["approved", "rejected"]}}}}}}}},
            "/k/contracts": {"get": {"tags": ["catalog"], "operationId": "listContracts",
                                     "summary": "查契约目录",
                                     "parameters": [{"name": "q", "in": "query", "schema": {"type": "string"}},
                                                    {"name": "risk", "in": "query", "schema": {"type": "string"}}]}},
            "/k/spec/{id}": {"get": {"tags": ["catalog"], "operationId": "getContractSpec",
                                     "summary": "看一条契约的完整参数格式",
                                     "parameters": [{"name": "id", "in": "path", "required": True,
                                                     "schema": {"type": "string"}}]}},
            "/k/ingest": {"post": {"tags": ["ingest"], "operationId": "ingestContracts",
                                   "summary": "导入接口（OpenAPI/表单/批量）"}},
            "/k/discover": {"post": {"tags": ["discover"], "operationId": "discoverAssets",
                                     "summary": "按 IP/网段发现 API 资产",
                                     "requestBody": {"content": {"application/json": {"schema": {
                                         "type": "object", "required": ["target"],
                                         "properties": {"target": {"type": "string", "example": "127.0.0.1"},
                                                        "ports": {"type": "array", "items": {"type": "integer"}},
                                                        "max_hosts": {"type": "integer", "example": 16}}}}}}}},
            "/k/assets": {"get": {"tags": ["discover"], "operationId": "listAssets",
                                  "summary": "已发现的资产"}},
            "/k/models": {"get": {"tags": ["model"], "operationId": "listModels",
                                  "summary": "模型池"}},
        },
    }


def save(tr: dict) -> str:
    os.makedirs(TRACE_DIR, exist_ok=True)
    p = os.path.join(TRACE_DIR, tr["trace_id"] + ".json")
    with open(p, "w", encoding="utf-8") as f:
        json.dump(tr, f, ensure_ascii=False, indent=1)
    return p


def load_trace(tid: str) -> dict | None:
    p = os.path.join(TRACE_DIR, tid + ".json")
    if not os.path.exists(p):
        return None
    with open(p, encoding="utf-8") as f:
        return json.load(f)


def run_async(goal: str, scenario: str, mode: str, parent: str | None = None,
              reset: bool = True, policy: dict | None = None) -> str:
    tid = "TRC-" + uuid.uuid4().hex[:10].upper()
    with LOCK:
        RUNS[tid] = {"status": "running", "t0": time.time(), "error": None,
                     "trace": None, "parent": parent, "goal": goal}

    def work():
        BUSY.acquire()
        try:
            if not reset:
                pass                       # 续跑：世界状态沿用，不重置
            out = agent.run(goal, scenario, mode=mode, reset=reset)
            tr = bridge.from_agent(out, goal=goal, trace_id=tid,
                                   policy={**(policy or {}), "scenario": scenario,
                                           "parent": parent})
            errs = T.validate(tr)
            tr["policy"]["validate_errors"] = errs
            save(tr)
            with LOCK:
                RUNS[tid].update({"status": "done", "trace": tr})
        except Exception as e:
            with LOCK:
                RUNS[tid].update({"status": "failed", "error": f"{type(e).__name__}: {e}"})
        finally:
            BUSY.release()               # 先松锁再置终态，避免下一条刚看到 done 就撞 409

    threading.Thread(target=work, daemon=True).start()
    return tid


def list_traces(limit: int = 20) -> list[dict]:
    if not os.path.isdir(TRACE_DIR):
        return []
    files = sorted((os.path.join(TRACE_DIR, f) for f in os.listdir(TRACE_DIR)
                    if f.endswith(".json")), key=os.path.getmtime, reverse=True)[:limit]
    out = []
    for p in files:
        try:
            with open(p, encoding="utf-8") as f:
                tr = json.load(f)
            out.append({"trace_id": tr.get("trace_id"), "goal": tr.get("goal"),
                        "steps": len(tr.get("steps") or []),
                        "errors": (tr.get("stats") or {}).get("errors", 0),
                        "elapsed_ms": tr.get("elapsed_ms"),
                        "retro_source": (tr.get("retro") or {}).get("source"),
                        "at": time.strftime("%Y-%m-%d %H:%M:%S",
                                            time.localtime(os.path.getmtime(p)))})
        except Exception:
            continue
    return out


class H(BaseHTTPRequestHandler):
    server_version = "kernel/0.2"

    def log_message(self, *a):           # 静音，不污染演示输出
        pass

    def _send(self, code: int, obj: dict) -> None:
        b = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def _send_html(self, code: int, html: str) -> None:
        b = html.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def _body(self) -> dict:
        n = int(self.headers.get("Content-Length") or 0)
        try:
            return json.loads(self.rfile.read(n) or b"{}")
        except Exception:
            return {}

    def do_GET(self):
        u, qs = urlparse(self.path), None
        qs = parse_qs(u.query)
        path = u.path
        if path == "/" or path == "/k":
            return self._send(200, {"ok": True, "name": "kernel service", "version": "0.2",
                                    "endpoints": ["POST /k/run", "GET /k/trace/{id}",
                                                  "POST /k/approve", "GET /k/traces",
                                                  "GET /k/contracts", "GET /k/health"]})
        if path == "/k/health":
            cat = merged_catalog()
            dead = set(tombstones())
            return self._send(200, {"ok": True, "contracts": len(cat),
                                    "seed": len(seed_catalog()), "registry": len(registry()),
                                    "registry_active": len([c for c in registry() if c["id"] not in dead]),
                                    "deleted": len(dead),
                                    "contract_problems": len(contracts.validate(cat)),
                                    "spec_problems": sum(1 for c in cat if spec.lint(c)),
                                    "busy": BUSY.locked(), "traces": len(list_traces(200)),
                                    "model": agent.MODEL,
                                    "roles": GW.cfg.get("roles") or {}})
        if path == "/k/ui":
            if not os.path.exists(UI_F):
                return self._send(404, {"ok": False, "error": "缺 kernel/ui.html"})
            with open(UI_F, encoding="utf-8") as f:
                return self._send_html(200, f.read())
        if path in ("/k/openapi.json", "/openapi.json"):
            return self._send(200, self_openapi())
        if path == "/k/registry":
            dead = set(tombstones())
            reg = [c for c in registry() if c["id"] not in dead]
            return self._send(200, {"ok": True, "count": len(reg), "deleted": len(dead), "items": [
                {**{k: c.get(k) for k in ("id", "object", "action_cn", "title", "method",
                                          "path", "risk", "needs_human")},
                 "required": ((c.get("params") or {}).get("required") or [])}
                for c in reg]})
        if path == "/k/assets":
            items = load_assets()
            return self._send(200, {"ok": True, "count": len(items), "assets": items})
        if path == "/k/assets/ledger.csv":
            text = ledger.to_csv(load_assets(), registry())
            b = text.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/csv; charset=utf-8")
            self.send_header("Content-Disposition",
                             'attachment; filename="asset-ledger-%s.csv"' % time.strftime("%Y%m%d"))
            self.send_header("Content-Length", str(len(b)))
            self.end_headers()
            return self.wfile.write(b)
        if path == "/k/models":
            return self._send(200, {"ok": True, **GW.safe_list()})
        if path.startswith("/k/spec/"):
            cid = path.split("/")[-1]
            for c in merged_catalog():
                if c["id"] == cid:
                    c2 = c if c.get("params_version") == "v2" else spec.upgrade(c)
                    return self._send(200, {"ok": True, "contract": c2,
                                            "lint": spec.lint(c2)})
            return self._send(404, {"ok": False, "error": "没有这个契约"})
        if path == "/k/traces":
            return self._send(200, {"ok": True, "items": list_traces(int((qs.get("limit") or [20])[0]))})
        if path == "/k/contracts":
            cat = merged_catalog()
            q = (qs.get("q") or [""])[0].strip()
            risk = (qs.get("risk") or [""])[0].strip()
            pool = [c for c in cat if (not risk or c["risk"] == risk)
                    and (not q or q in c["id"] or q in (c.get("desc") or "")
                         or q in (c.get("title") or ""))]
            lim = int((qs.get("limit") or [20])[0])
            return self._send(200, {"ok": True, "total": len(pool),
                                    "items": [{k: c.get(k) for k in
                                               ("id", "title", "risk", "needs_human", "method",
                                                "path", "sla_ms", "object", "action_cn")}
                                              for c in pool[:lim]]})
        if path.startswith("/k/trace/"):
            tid = path.split("/")[-1]
            with LOCK:
                r = RUNS.get(tid)
                st = dict(r) if r else None
            if st and st["status"] == "running":
                return self._send(200, {"ok": True, "status": "running", "trace_id": tid,
                                        "elapsed_ms": int((time.time() - st["t0"]) * 1000)})
            tr = load_trace(tid) or (st or {}).get("trace")
            if not tr:
                return self._send(404, {"ok": False, "error": "没有这条轨迹"})
            return self._send(200, {"ok": True, "status": "done", "trace": tr,
                                    "view": view.to_view(tr),
                                    "validate_errors": tr.get("policy", {}).get("validate_errors", [])})
        return self._send(404, {"ok": False, "error": "未知路径"})

    def do_POST(self):
        u = urlparse(self.path)
        body = self._body()
        path = u.path

        if path == "/k/run":
            goal = (body.get("goal") or body.get("question") or "").strip()
            if not goal:
                return self._send(400, {"ok": False, "error": "goal 不能为空"})
            if BUSY.locked():
                return self._send(409, {"ok": False, "error": "另一条轨迹还在跑（同一时刻一条，避免状态串味）"})
            runtime.reset(body.get("scenario") or "normal")
            tid = run_async(goal, body.get("scenario") or "normal",
                            body.get("mode") or "llm",
                            policy={k: body[k] for k in ("allow_write",) if k in body})
            return self._send(200, {"ok": True, "trace_id": tid, "status": "running"})

        if path == "/k/models":
            # 两种用法：{name, cfg} 增改一个后端；{role, provider} 绑角色
            try:
                if body.get("role"):
                    return self._send(200, GW.set_role(body["role"], body.get("provider") or ""))
                if body.get("name") and body.get("cfg"):
                    return self._send(200, GW.set_provider(body["name"], body["cfg"]))
                return self._send(400, {"ok": False, "error": "要么 {name, cfg}，要么 {role, provider}"})
            except ValueError as e:
                return self._send(400, {"ok": False, "error": str(e)})

        if path == "/k/models/test":
            return self._send(200, GW.test((body.get("name") or "").strip() or "local-4b"))

        if path == "/k/ingest":
            src = body.get("openapi") if isinstance(body.get("openapi"), dict) else None
            try:
                if src:
                    cs = ingest.from_openapi(src, prefix=body.get("prefix") or "",
                                             owner=body.get("owner") or "",
                                             domain_cn=body.get("domain_cn") or "")
                elif isinstance(body.get("form"), dict):
                    cs = [ingest.from_form(body["form"])]
                elif isinstance(body.get("contracts"), list):
                    cs = [c if c.get("params_version") == "v2" else spec.upgrade(c)
                          for c in body["contracts"]]
                else:
                    return self._send(400, {"ok": False,
                                            "error": "给 openapi / form / contracts 之一"})
            except ValueError as e:
                return self._send(400, {"ok": False, "error": str(e)})

            audit = ingest.audit(cs)
            if body.get("dry_run"):
                return self._send(200, {"ok": True, "dry_run": True, "imported": len(cs),
                                        "contracts": cs, "audit": audit})
            old = registry()
            merged, rep = ingest.merge(old, cs)
            os.makedirs(BASE, exist_ok=True)
            with open(REGISTRY, "w", encoding="utf-8") as f:
                json.dump(merged, f, ensure_ascii=False, indent=1)
            return self._send(200, {"ok": True, "imported": len(cs), **rep,
                                    "audit": audit, "total_after_merge": len(merged_catalog())})

        if path == "/k/discover":
            target = (body.get("target") or "").strip()
            if not target:
                return self._send(400, {"ok": False, "error": "target 不能为空，如 127.0.0.1 或 192.168.1.0/24"})
            if not SCAN_LOCK.acquire(False):
                return self._send(409, {"ok": False, "error": "已经在扫了，别并发"})
            try:
                r = discover.scan(target, body.get("ports") or None,
                                  max_hosts=int(body.get("max_hosts") or 16),
                                  timeout=float(body.get("timeout") or 0.8))
            finally:
                SCAN_LOCK.release()
            if not r.get("ok"):
                return self._send(400, r)
            merged = None
            old = load_assets()
            key = lambda a: (a["host"], a["port"])
            by = {key(a): a for a in old}
            for a in r["assets"]:
                by[key(a)] = a
            save_assets(list(by.values()))
            with_addr = [a for a in r["assets"]
                         if a["proto"] in ("openapi", "swagger", "wsdl", "graphql", "traffic")]
            return self._send(200, {**r, "documented": len(with_addr),
                                    "stored_total": len(by)})

        if path == "/k/assets/from-har":
            har = body.get("har")
            if not isinstance(har, dict):
                return self._send(400, {"ok": False,
                                        "error": "给 har：浏览器 DevTools 或 mitmproxy 导出的 .har 内容"})
            host = (body.get("host") or "").strip()
            parsed = discover.from_har(har, host=host)
            if not parsed["total"]:
                return self._send(400, {"ok": False,
                                        "error": "HAR 里没有可用的 http(s) 请求"})
            h = host or (parsed["hosts"][0][0] if parsed["hosts"] else "unknown")
            src_ports = sorted({e.get("port") for e in parsed["endpoints"] if e.get("port")})
            # 流量资产不绑端口（port=0），否则会覆盖同 host:port 的真实服务资产
            asset = {"host": h, "port": 0, "scheme": "http", "open": True,
                     "proto": "traffic", "title": f"流量 {h}（来源端口 {','.join(map(str, src_ports)) or '未知'}）",
                     "server": "", "doc_url": "", "endpoints": parsed["total"],
                     "note": f"HAR 反推：{parsed['total']} 个路径模板，"
                             f"{sum(e['count'] for e in parsed['endpoints'])} 次请求",
                     "at": time.strftime("%Y-%m-%d %H:%M:%S"),
                     "endpoints_list": parsed}
            old = load_assets()
            by = {(a["host"], a["port"]): a for a in old}
            by[(h, 0)] = asset
            save_assets(list(by.values()))
            return self._send(200, {"ok": True, "asset": asset,
                                    "endpoints": parsed["endpoints"][:40],
                                    "total": parsed["total"], "hosts": parsed["hosts"],
                                    "stored_total": len(by)})

        if path in ("/k/contracts/delete", "/k/contracts/restore"):
            want = pick_ids(body)
            if not want:
                return self._send(400, {"ok": False,
                                        "error": "要指定 ids / prefix / domain，比如 {\"prefix\":\"led_127001_\"}"})
            cat = merged_catalog(include_deleted=True)
            exists = {c["id"] for c in cat}
            hit = tomb_hit(want, exists)
            dead = tombstones()
            if path.endswith("delete"):
                new_dead = sorted(set(dead) | set(hit))
            else:
                new_dead = sorted(x for x in dead if x not in set(hit))
            if body.get("dry_run"):
                return self._send(200, {"ok": True, "dry_run": True, "hit": hit[:50],
                                        "matched": len(hit), "deleted_would_be": len(new_dead)})
            save_tombstones(new_dead)
            return self._send(200, {"ok": True, "action": "delete" if path.endswith("delete") else "restore",
                                    "matched": len(hit), "hit": hit[:50],
                                    "deleted": len(new_dead),
                                    "contracts": len(merged_catalog())})

        if path == "/k/assets/from-ledger":
            csv_text = body.get("csv") or ""
            if not isinstance(csv_text, str) or not csv_text.strip():
                return self._send(400, {"ok": False, "error": "给 csv：下载的台账标注后原样贴回来（或上传文件）"})
            rows_in, head_err = ledger.parse(csv_text)
            if head_err:
                return self._send(400, {"ok": False, "error": "；".join(head_err)})
            if not rows_in:
                return self._send(400, {"ok": False, "error": "台账里没有可读的行"})
            made, skipped = ledger.to_contracts(rows_in, registry())
            dels = ledger.deletions(rows_in)
            audit = ledger.audit(made) if made else {}
            lint = ledger.lint_all(made) if made else []
            if body.get("dry_run") or (not made and not dels):
                return self._send(200, {"ok": True, "dry_run": bool(body.get("dry_run")),
                                        "rows": len(rows_in), "imported": len(made),
                                        "contracts": made[:20], "skipped": skipped[:40],
                                        "delete": dels[:20], "audit": audit, "lint": lint})
            merged, rep = ingest.merge(registry(), made)
            with open(REGISTRY, "w", encoding="utf-8") as f:
                json.dump(merged, f, ensure_ascii=False, indent=1)
            dead = tombstones()
            dead_before = len(dead)
            if dels:
                cat = merged_catalog(include_deleted=True)
                exist = {c["id"] for c in cat}
                # 主路径：域名前缀 + 路径精确匹配（方法可能为空，不能靠拼 id 猜）
                by_path = {c["id"] for c in cat
                           if any(c.get("domain") == d["prefix"] and c.get("path") == d["path"]
                                  for d in dels)}
                hit = by_path | set(tomb_hit([d["id"] for d in dels], exist))
                dead = sorted(set(dead) | set(hit))
                save_tombstones(dead)
            return self._send(200, {"ok": True, "rows": len(rows_in), "imported": len(made),
                                    **rep, "audit": audit, "lint": lint,
                                    "delete_hit": len(dead) - dead_before,
                                    "deleted_total": len(dead),
                                    "skipped": skipped[:40],
                                    "total_after_merge": len(merged_catalog())})

        if path == "/k/assets/to-contracts":
            wanted = body.get("picks") or []      # [{"host","port"}] 或留空=全部有文档的
            items = load_assets()
            picks = items if not wanted else [
                a for a in items
                if any(a["host"] == w.get("host") and a["port"] == int(w.get("port") or 0) for w in wanted)]
            made, skipped = [], []
            for a in picks:
                cs = discover.to_contracts(a)
                if cs:
                    made += cs
                else:
                    skipped.append({"host": a["host"], "port": a["port"],
                                    "why": f"proto={a['proto']}，无自描述文档，需人工补 OpenAPI 或字段表单"})
            if not made:
                return self._send(200, {"ok": True, "imported": 0, "skipped": skipped})
            audit = ingest.audit(made)
            if body.get("dry_run"):
                return self._send(200, {"ok": True, "dry_run": True, "imported": len(made),
                                        "contracts": made[:20], "audit": audit, "skipped": skipped})
            merged, rep = ingest.merge(registry(), made)
            with open(REGISTRY, "w", encoding="utf-8") as f:
                json.dump(merged, f, ensure_ascii=False, indent=1)
            return self._send(200, {"ok": True, "imported": len(made), **rep,
                                    "audit": audit, "skipped": skipped,
                                    "total_after_merge": len(merged_catalog())})

        if path == "/k/approve":
            tid = (body.get("trace_id") or "").strip()
            decision = body.get("decision")
            if decision not in ("approved", "rejected"):
                return self._send(400, {"ok": False, "error": "decision 只能是 approved / rejected"})
            tr = load_trace(tid) if tid else None
            if not tr:
                return self._send(404, {"ok": False, "error": "没有这条轨迹，先 /k/run"})
            if not tr.get("steps") or tr["steps"][-1].get("kind") != "human":
                return self._send(409, {"ok": False,
                              "error": "这条轨迹没停在人工节点，不需要批"})
            if BUSY.locked():
                return self._send(409, {"ok": False, "error": "还有轨迹在跑，稍等"})
            r = runtime.set_approval(decision)
            if not r.get("ok"):
                return self._send(400, {"ok": False, "error": r.get("error") or "设置审批状态失败"})
            new_id = run_async(tr.get("goal") or "", tr.get("policy", {}).get("scenario") or "normal",
                               tr.get("mode") or "llm", parent=tid, reset=False)
            return self._send(200, {"ok": True, "trace_id": new_id, "parent": tid,
                                    "decision": decision})

        return self._send(404, {"ok": False, "error": "未知路径"})


def main() -> None:
    agent.RETRIEVER.build_index()
    print(f"[kernel] http://127.0.0.1:{PORT}  model={agent.MODEL}  "
          f"index={'ready' if agent.RETRIEVER.ready else 'miss'}  traces={TRACE_DIR}")
    ThreadingHTTPServer(("127.0.0.1", PORT), H).serve_forever()


if __name__ == "__main__":
    main()

