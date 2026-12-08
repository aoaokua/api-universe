"""执行器适配层 —— 内核唯一需要“接地”的地方。

接口固定：execute(contract, args) -> ExecResult
落地方式随便换：
    demo        进程内模拟企业世界（本文件里的 DemoWorld）
    production  HTTP 网关照 method/path 发出去（MCP / AI 网关 / API 中台都行）
    friday      把元工具当成“接口”，args 就是元工具参数
"""
from __future__ import annotations

from .core import ExecResult


class DemoWorld:
    """把 api-universe-demo 的 runtime 包成标准执行器。"""

    def __init__(self, runtime):
        self.rt = runtime

    def execute(self, contract: dict, args: dict) -> ExecResult:
        res, ms, http = self.rt.execute(contract, args)
        return ExecResult(ok=bool(res.get("ok")) and http < 400, http=http, ms=ms, data=res)


class HttpGateway:
    """真实网关：契约里的 method/path 直接发出去。这里只留骨架，别在生产里裸用。"""

    def __init__(self, base_url: str, token: str = "", timeout: int = 30):
        self.base_url, self.token, self.timeout = base_url.rstrip("/"), token, timeout

    def execute(self, contract: dict, args: dict) -> ExecResult:
        import json
        import time
        import urllib.error
        import urllib.request
        url = self.base_url + contract["path"]
        data = json.dumps(args).encode() if contract["method"] != "GET" else None
        req = urllib.request.Request(url, data=data, method=contract["method"],
                                     headers={"Content-Type": "application/json",
                                              **({"Authorization": f"Bearer {self.token}"} if self.token else {})})
        t0 = time.time()
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                body = r.read().decode("utf-8", "ignore")
                return ExecResult(True, r.status, int((time.time() - t0) * 1000),
                                  {"raw": body[:2000]})
        except urllib.error.HTTPError as e:
            return ExecResult(False, e.code, int((time.time() - t0) * 1000), {"error": str(e)})
        except Exception as e:                       # 超时/连接失败，统一按 599 记
            return ExecResult(False, 599, int((time.time() - t0) * 1000), {"error": str(e)})


class ToolBridge:
    """把“元工具/元技能”包成执行器：Friday 的路径库可以直接当契约目录用。"""

    def __init__(self, call_tool):
        self.call_tool = call_tool                   # fn(tool_name, args) -> dict

    def execute(self, contract: dict, args: dict) -> ExecResult:
        res = self.call_tool(contract["id"], args) or {}
        ok = bool(res.get("ok"))
        return ExecResult(ok=ok, http=200 if ok else 500, ms=int(res.get("ms") or 0), data=res)
