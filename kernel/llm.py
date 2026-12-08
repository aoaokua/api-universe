"""模型网关 —— 各种大模型接口都能配进来，按角色分工。

为什么不是几个环境变量：一个系统里至少有三种活（规划、打分、复盘），
它们对模型的要求不一样（要不要思考、要不要长上下文、贵不贵）。
散在 env 里就没法"A 阶段用本地 4B，B 阶段用云端大模型"，也没法证伪"换个模型是不是更好"。

配置存 `models.json`，五类后端：
    ollama      本地（/api/chat，支持 think=false 关思考，4B 用这个）
    openai      任何 OpenAI 兼容端点（vLLM / 豆包 / 千问 / DeepSeek / Azure 都行）
    anthropic   Claude
    gemini      Google
    custom      自研（按 chat() 里给的请求/响应形状扩展）

API key 只写环境变量名，不写明文 —— 配置文件会被拷来拷去，别把钥匙写进去。
"""
from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CFG = os.path.join(BASE, "models.json")

DEFAULT = {
    "providers": {
        "local-4b": {"kind": "ollama",
                     "base_url": os.environ.get("DEMO_OLLAMA", "http://127.0.0.1:11435"),
                     "model": "SparkLLM/Spark-X2.6-4B:q4_k_m", "num_ctx": 32768,
                     "think": False, "timeout": 120},
        "dashscope": {"kind": "openai", "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1",
                      "model": "qwen-plus", "api_key_env": "DASHSCOPE_API_KEY"},
        "deepseek": {"kind": "openai", "base_url": "https://api.deepseek.com/v1",
                     "model": "deepseek-chat", "api_key_env": "DEEPSEEK_API_KEY"},
        "openai": {"kind": "openai", "base_url": "https://api.openai.com/v1",
                   "model": "gpt-4o-mini", "api_key_env": "OPENAI_API_KEY"},
        "claude": {"kind": "anthropic", "base_url": "https://api.anthropic.com",
                   "model": "claude-sonnet-4", "api_key_env": "ANTHROPIC_API_KEY"},
        "gemini": {"kind": "gemini", "base_url": "https://generativelanguage.googleapis.com/v1beta",
                   "model": "gemini-2.5-flash", "api_key_env": "GEMINI_API_KEY"},
    },
    "roles": {"planner": "local-4b", "rank": "local-4b", "retro": "local-4b"},
}

KINDS = {"ollama", "openai", "anthropic", "gemini"}


def load_cfg() -> dict:
    if not os.path.exists(CFG):
        with open(CFG, "w", encoding="utf-8") as f:
            json.dump(DEFAULT, f, ensure_ascii=False, indent=1)
        cfg = json.loads(json.dumps(DEFAULT))
    else:
        with open(CFG, encoding="utf-8") as f:
            cfg = json.load(f)
        cfg.setdefault("providers", {})
        cfg.setdefault("roles", {})
    # 本地推理端口随机器变：DEMO_OLLAMA 覆盖所有 ollama 后端，免得换机器改配置文件
    env_base = os.environ.get("DEMO_OLLAMA")
    if env_base:
        for c in (cfg.get("providers") or {}).values():
            if isinstance(c, dict) and c.get("kind") == "ollama":
                c["base_url"] = env_base
    return cfg


def save_cfg(cfg: dict) -> None:
    with open(CFG, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=1)


def _key(cfg: dict) -> str:
    return os.environ.get(cfg.get("api_key_env") or "", "") if cfg.get("api_key_env") else ""


def _post(url: str, payload: dict, headers: dict, timeout: int) -> dict:
    req = urllib.request.Request(url, data=json.dumps(payload).encode(), method="POST",
                                 headers={"Content-Type": "application/json", **headers})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8", "ignore"))


class ModelGateway:
    def __init__(self, path: str = CFG):
        self.path = path
        self.cfg = load_cfg()

    # --- 配置 ---
    def providers(self) -> dict:
        return self.cfg.get("providers") or {}

    def safe_list(self) -> dict:
        out = {}
        for n, c in self.providers().items():
            out[n] = {k: v for k, v in c.items() if k != "api_key"}
            out[n]["key_present"] = bool(_key(c)) if c.get("api_key_env") else True
        return {"providers": out, "roles": self.cfg.get("roles") or {}}

    def set_provider(self, name: str, cfg: dict) -> dict:
        if not name or not isinstance(cfg, dict):
            raise ValueError("要 name 和 cfg")
        if cfg.get("kind") not in KINDS:
            raise ValueError(f"kind 只能是 {sorted(KINDS)}")
        for k in ("base_url", "model"):
            if not cfg.get(k):
                raise ValueError(f"缺 {k}")
        if cfg.get("api_key"):
            raise ValueError("不要把 key 写进配置：填 api_key_env 环境变量名")
        self.cfg["providers"][name] = cfg
        save_cfg(self.cfg)
        return {"ok": True, "name": name}

    def set_role(self, role: str, provider: str) -> dict:
        if provider not in self.providers():
            raise ValueError(f"没有这个 provider: {provider}")
        self.cfg.setdefault("roles", {})[role] = provider
        save_cfg(self.cfg)
        return {"ok": True, "role": role, "provider": provider}

    def resolve(self, *, role: str | None = None, name: str | None = None) -> tuple[str, dict]:
        n = name or (self.cfg.get("roles") or {}).get(role or "planner") or "local-4b"
        c = self.providers().get(n)
        if not c:
            raise ValueError(f"没有这个 provider: {n}")
        return n, c

    # --- 调用 ---
    def chat(self, messages: list[dict], *, role: str | None = None, name: str | None = None,
             temperature: float = 0.2, max_tokens: int = 1024, think: bool | None = None) -> dict:
        pname, c = self.resolve(role=role, name=name)
        t0 = time.time()
        timeout = int(c.get("timeout") or 120)
        try:
            kind = c["kind"]
            if kind == "ollama":
                url = c["base_url"].rstrip("/") + "/api/chat"
                body = {"model": c["model"], "messages": messages, "stream": False,
                        "think": bool(c.get("think") if think is None else think),
                        "options": {"temperature": temperature, "num_predict": max_tokens,
                                    **({"num_ctx": c["num_ctx"]} if c.get("num_ctx") else {})}}
                r = _post(url, body, {}, timeout)
                text = ((r.get("message") or {}).get("content") or "").strip()
                usage = {"in": r.get("prompt_eval_count", 0), "out": r.get("eval_count", 0)}
            elif kind == "openai":
                url = c["base_url"].rstrip("/") + "/chat/completions"
                r = _post(url, {"model": c["model"], "messages": messages,
                                "temperature": temperature, "max_tokens": max_tokens},
                          {"Authorization": f"Bearer {_key(c)}"} if _key(c) else {}, timeout)
                text = (r["choices"][0]["message"]["content"] or "").strip()
                u = r.get("usage") or {}
                usage = {"in": u.get("prompt_tokens", 0), "out": u.get("completion_tokens", 0)}
            elif kind == "anthropic":
                sys_msg = "\n".join(m["content"] for m in messages if m["role"] == "system")
                rest = [m for m in messages if m["role"] != "system"]
                r = _post(c["base_url"].rstrip("/") + "/v1/messages",
                          {"model": c["model"], "messages": rest, "max_tokens": max_tokens,
                           "temperature": temperature, **({"system": sys_msg} if sys_msg else {})},
                          {"x-api-key": _key(c), "anthropic-version": "2023-06-01"}, timeout)
                text = "".join(b.get("text", "") for b in r.get("content") or []).strip()
                u = r.get("usage") or {}
                usage = {"in": u.get("input_tokens", 0), "out": u.get("output_tokens", 0)}
            else:                                   # gemini
                url = (c["base_url"].rstrip("/") + f"/models/{c['model']}:generateContent"
                       + (f"?key={_key(c)}" if _key(c) else ""))
                parts = [{"text": m["content"]} for m in messages]
                r = _post(url, {"contents": [{"parts": parts}],
                                "generationConfig": {"temperature": temperature,
                                                     "maxOutputTokens": max_tokens}}, {}, timeout)
                text = "".join(p.get("text", "") for p in
                               (r["candidates"][0]["content"].get("parts") or [])).strip()
                usage = {"in": 0, "out": 0}
            return {"ok": True, "provider": pname, "model": c["model"], "text": text,
                    "usage": usage, "ms": int((time.time() - t0) * 1000)}
        except urllib.error.HTTPError as e:
            return {"ok": False, "provider": pname, "ms": int((time.time() - t0) * 1000),
                    "http": e.code, "error": (e.read() or b"")[:300].decode("utf-8", "ignore")}
        except Exception as e:
            return {"ok": False, "provider": pname, "ms": int((time.time() - t0) * 1000),
                    "error": f"{type(e).__name__}: {e}"}

    def test(self, name: str) -> dict:
        r = self.chat([{"role": "user", "content": "只回一个字：好"}], name=name, max_tokens=16)
        return {**r, "name": name}


if __name__ == "__main__":                 # python -m kernel.llm [provider]
    import sys
    g = ModelGateway()
    print(json.dumps(g.safe_list(), ensure_ascii=False, indent=1))
    n = sys.argv[1] if len(sys.argv) > 1 else "local-4b"
    print(json.dumps(g.test(n), ensure_ascii=False, indent=1)[:600])
