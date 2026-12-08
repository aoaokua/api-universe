"""资产发现 —— 从一个 IP / 网段出发，找出上面有哪些 API，以及它们是什么协议。

只做「发现与识别」，不做利用：
    只做 TCP connect（不搞 SYN 半开、不做包构造），速率受控，单机最多 max_hosts 台
    只拉公开文档（openapi/swagger/wsdl/graphql introspection/根路径），不试凭据、不爆破
    无法识别的就标 unknown，不猜；发现的资产要人确认才转成契约

为什么值得单独一层：企业的 API 资产从来不在一个清单里。有的在网关上、有的系统自己吐
swagger、有的只有 WSDL、有的连文档都没有。你要编排它们，第一步是**知道它们在哪**。

识别顺序（先证据后猜测）：
    1. 端口开放？ 2. HTTP 通吗？ 3. 有文档吗（JSON 带 openapi/swagger 键 / WSDL XML / graphql）
    4. 看 header 与路径推断（gRPC、私有 JSON、静态页）
    5. 都没有 → unknown
"""
from __future__ import annotations

import ipaddress
import json
import re
import socket
import ssl
import time
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET

HTTP_PORTS = [80, 443, 8000, 8080, 8443, 3000, 5000, 5001, 8888, 9000, 9090, 7070, 9443, 8090]
API_PORTS = [8010, 8099, 8630, 8631, 8081, 8091, 9001, 9091]     # 私有/自建 API 常见
DB_PORTS = {3306: "MySQL", 5432: "PostgreSQL", 1433: "SQL Server", 1521: "Oracle",
            27017: "MongoDB", 6379: "Redis", 9200: "Elasticsearch"}
MQ_PORTS = {9092: "Kafka", 5672: "RabbitMQ", 1883: "MQTT"}
GRPC_PORTS = [50051, 9090]

DOC_PATHS = ["/openapi.json", "/swagger.json", "/v3/api-docs", "/v2/api-docs",
             "/api-docs", "/swagger/v1/swagger.json", "/openapi.yaml",
             "/?wsdl", "/wsdl", "/soap", "/graphql", "/graphiql", "/api/graphql"]

DEFAULT_PORTS = HTTP_PORTS + API_PORTS + GRPC_PORTS


def _tcp(host: str, port: int, timeout: float = 0.8) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except Exception:
        return False


def _fetch(host: str, port: int, path: str, timeout: float = 2.5) -> tuple[int, dict, str]:
    """返回 (status, headers, body_head)。https 不校验证书（内网自签很常见，但只读不写）。"""
    scheme = "https" if port in (443, 8443, 9443, 5001, 9091) else "http"
    url = f"{scheme}://{host}:{port}{path}"
    ctx = ssl._create_unverified_context()
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "kernel-discovery/0.1",
                                                   "Accept": "*/*"})
        with urllib.request.urlopen(req, timeout=timeout, context=ctx) as r:
            body = r.read(300_000).decode("utf-8", "ignore")
            return r.status, dict(r.headers), body
    except urllib.error.HTTPError as e:
        try:
            body = e.read(50_000).decode("utf-8", "ignore")
        except Exception:
            body = ""
        return e.code, dict(e.headers or {}), body
    except Exception:
        return 0, {}, ""


def _title(html: str) -> str:
    low = html.lower()
    i, j = low.find("<title>"), low.find("</title>")
    if i >= 0 and j > i:
        return html[i + 7:j].strip()[:60]
    return ""


def _looks_openapi(obj) -> str:
    if isinstance(obj, dict):
        if "openapi" in obj and "paths" in obj:
            return "openapi"
        if obj.get("swagger") and ("paths" in obj or "definitions" in obj):
            return "swagger"
    return ""


def _looks_wsdl(text: str) -> bool:
    if not text or "wsdl" not in text.lower()[:4000]:
        return False
    try:
        root = ET.fromstring(text[:200_000].encode("utf-8", "ignore"))
        return "definitions" in root.tag.lower() or "description" in root.tag.lower()
    except Exception:
        return "definitions" in text[:4000].lower()


def _looks_graphql(text: str) -> bool:
    try:
        obj = json.loads(text)
        d = obj.get("data") if isinstance(obj, dict) else None
        return isinstance(d, dict) and "__schema" in d
    except Exception:
        return False


def probe(host: str, port: int) -> dict | None:
    """探一个端口。开放且能识别就返回资产；只是开着但看不出是什么，也返回（标 unknown）。"""
    if not _tcp(host, port):
        return None
    scheme = "https" if port in (443, 8443, 9443, 5001, 9091) else "http"
    asset = {"host": host, "port": port, "scheme": scheme, "open": True,
             "proto": "unknown", "server": "", "title": "", "doc_url": "",
             "endpoints": 0, "note": "", "at": time.strftime("%Y-%m-%d %H:%M:%S")}

    if port in DB_PORTS:
        asset.update(proto="database", title=DB_PORTS[port], note="非 HTTP，需驱动/直连接入")
        return asset
    if port in MQ_PORTS:
        asset.update(proto="message_queue", title=MQ_PORTS[port], note="消息协议，不是 REST")
        return asset
    if port in GRPC_PORTS:
        asset.update(proto="grpc?", title="gRPC 候选端口",
                     note="gRPC 需 reflection 才能导契约，未自动探测")
        return asset

    # 1) 根路径：拿 server / title
    st, hd, body = _fetch(host, port, "/")
    asset["server"] = hd.get("Server", "")[:50]
    asset["title"] = _title(body)
    if st:
        asset["note"] = f"根路径 HTTP {st}"

    # 2) 文档探测
    for p in DOC_PATHS:
        st2, hd2, body2 = _fetch(host, port, p)
        if not st2 or st2 >= 400:
            continue
        kind = ""
        endpoints = 0
        obj = None
        try:
            obj = json.loads(body2)
        except Exception:
            obj = None
        k = _looks_openapi(obj) if obj is not None else ""
        if k:
            kind = k
            endpoints = len((obj.get("paths") or {}))
        elif _looks_wsdl(body2):
            kind = "wsdl"
            endpoints = body2.lower().count("<operation")
        elif _looks_graphql(body2):
            kind = "graphql"
            types = ((obj.get("data") or {}).get("__schema") or {}).get("types") or []
            endpoints = len(types)
        if kind:
            asset.update(proto=kind, doc_url=f"{scheme}://{host}:{port}{p}",
                         endpoints=endpoints, note=f"文档 {p}")
            if kind in ("openapi", "swagger") and isinstance(obj, dict):
                eps = doc_endpoints(obj)
                asset["endpoints_list"] = {"endpoints": eps, "via": "doc", "total": len(eps),
                                           "note": f"来自自描述文档 {p}（路径+方法都是它自己写的）"}
            return asset

    # 3) 没有文档：看 header / body 猜
    ct = (hd.get("Content-Type") or "").lower()
    if "grpc" in (hd.get("Content-Type") or "").lower():
        asset.update(proto="grpc", note="响应 content-type 含 grpc")
    elif "json" in ct:
        try:
            j = json.loads(body) if body.strip().startswith("{") else None
        except Exception:
            j = None
        asset.update(proto="json_api", title=asset["title"] or "JSON API",
                     endpoints=0,
                     note="私有 JSON API，无自描述文档（需人工补 OpenAPI 或字段表单）")
    elif "<html" in body[:200].lower() or "text/html" in ct:
        asset.update(proto="web", title=asset["title"] or "Web 站点",
                     note="HTML 站点，非接口服务")
    else:
        asset.update(proto="unknown", note=asset["note"] or "端口开放但无法识别")
    return asset


def expand_target(target: str) -> list[str]:
    """支持 127.0.0.1 / 192.168.1.5 / 192.168.1.0/24。"""
    t = target.strip()
    if "/" in t:
        net = ipaddress.ip_network(t, strict=False)
        return [str(ip) for ip in net.hosts()]
    if "," in t:
        return [x.strip() for x in t.split(",") if x.strip()]
    return [t]


def scan(target: str, ports=None, *, max_hosts: int = 16,
         timeout: float = 0.8, collect: bool = True) -> dict:
    """温和扫描：端口支持范围（"8000-8100,8443"），端口数 × 主机数受控，串行探测。
    对没有文档的服务，再往下走一层：抓页面与脚本，抽出字面路径（不调用验证）。"""
    hosts = expand_target(target)
    if len(hosts) > max_hosts:
        return {"ok": False, "error": f"目标 {len(hosts)} 台超过上限 {max_hosts}，"
                                      f"缩小网段或调大 max_hosts", "assets": []}
    ps = parse_ports(ports)
    assets, t0 = [], time.time()
    for h in hosts:
        for p in ps:
            a = probe(h, p)
            if not a:
                continue
            if collect and a["proto"] in ("web", "json_api", "unknown"):
                ex = collect_endpoints(a)
                if ex["endpoints"]:
                    a["endpoints_list"] = ex
                    a["note"] = ((a.get("note") or "") + f"；抽到 {len(ex['endpoints'])} 条字面路径").lstrip("；")
            assets.append(a)
    return {"ok": True, "target": target, "hosts": len(hosts), "ports": len(ps),
            "port_spec": str(ports or "常用集"), "assets": assets,
            "ms": int((time.time() - t0) * 1000),
            "note": "只做了 connect 探测、公开文档抓取与页面字面路径抽取；未做利用、未试凭据"}


def doc_endpoints(obj: dict, limit: int = 200) -> list[dict]:
    """自描述文档里的「路径 + 方法」明细（OpenAPI 3 / Swagger 2 都是 paths 下挂 method）。"""
    out = []
    for path, item in ((obj or {}).get("paths") or {}).items():
        if not isinstance(item, dict):
            continue
        for m in ("get", "post", "put", "patch", "delete", "head", "options"):
            if m in item:
                out.append({"method": m.upper(), "path": path, "source": "doc"})
                if len(out) >= limit:
                    return out
    return out


def to_contracts(asset: dict) -> list[dict]:
    """把一只能生成契约的资产转成契约。
    只有两条路算证据：自描述文档（openapi/swagger）、真实流量（HAR 的 method+status）。
    单从页面抽到的字面路径只有路径没有方法，只能当候选，不生成契约——不猜。"""
    from . import ingest
    if asset.get("proto") in ("openapi", "swagger") and asset.get("doc_url"):
        doc = fetch_doc(asset["doc_url"])
        if not doc:
            return []
        prefix = f"disc_{asset['host'].replace('.', '')}_{asset['port']}"
        return ingest.from_openapi(doc, prefix=prefix, owner="资产发现",
                                   domain_cn=f"发现资产 {asset['host']}:{asset['port']}")
    if asset.get("proto") == "traffic" and (asset.get("endpoints_list") or {}).get("endpoints"):
        return endpoints_to_contracts(asset, asset["endpoints_list"]["endpoints"])
    return []


def fetch_doc(url: str) -> dict | None:
    try:
        with urllib.request.urlopen(urllib.request.Request(url), timeout=5,
                                    context=ssl._create_unverified_context()) as r:
            return json.loads(r.read(2_000_000).decode("utf-8", "ignore"))
    except Exception:
        return None


# ==================== 端口范围 ====================
def parse_ports(spec, *, cap: int = 512) -> list[int]:
    """'8000-8100,8443' / [8080] / 8080 / None → [int]。单段最多 256 个，总数 cap。"""
    if spec is None or spec == "" or spec == []:
        return DEFAULT_PORTS
    if isinstance(spec, int):
        return [spec]
    toks = [str(x) for x in spec] if isinstance(spec, list) else \
        str(spec).replace("，", ",").replace("~", "-").split(",")
    items: list[int] = []
    for t in toks:
        t = t.strip()
        if not t:
            continue
        if "-" in t:
            a, b = t.split("-", 1)
            try:
                lo, hi = int(a), int(b)
            except ValueError:
                continue
            lo, hi = min(lo, hi), max(lo, hi)
            items += list(range(lo, min(hi, lo + 256) + 1))
        else:
            try:
                items.append(int(t))
            except ValueError:
                continue
    seen, out = set(), []
    for p in items:
        if 0 < p < 65536 and p not in seen:
            seen.add(p)
            out.append(p)
        if len(out) >= cap:
            break
    return out or DEFAULT_PORTS


# ==================== 路径收集：从页面与脚本里抽（L2） ====================
PATH_RE = re.compile(r"""["'`](/[A-Za-z0-9_\-./{}:$]{2,90})["'`]""")
SKIP_EXT = (".js", ".css", ".png", ".jpg", ".jpeg", ".gif", ".svg", ".ico",
            ".woff", ".woff2", ".map", ".html", ".mp4", ".webp")
API_HINT = ("/api", "/v1", "/v2", "/v3", "/k/", "/rest", "/graphql", "/openapi",
            "/swagger", "/service", "/data", "/admin", "/auth", "/api-docs")
SCRIPT_RE = re.compile(r"""<script[^>]+src=["']([^"']+)["']""", re.I)
LINK_RE = re.compile(r"""<a[^>]+href=["']([^"']+)["']""", re.I)


def extract_paths(text: str) -> list[str]:
    """从 HTML/JS 文本里抽字面路径。这是公开信息，不是猜。"""
    out, seen = [], set()
    for m in PATH_RE.finditer(text or ""):
        p = m.group(1)
        if p.startswith("//") or p.endswith(SKIP_EXT):
            continue
        if not any(h in p for h in API_HINT) and p.count("/") < 2:
            continue
        if p not in seen:
            seen.add(p)
            out.append(p)
    return out


def collect_endpoints(asset: dict, *, max_js: int = 5, timeout: float = 2.5) -> dict:
    """L2：抓首页 + 同源脚本，抽出字面路径。没有实际调用验证，标注清楚。"""
    host, port, scheme = asset["host"], asset["port"], asset["scheme"]
    found: list[str] = []
    files = 0
    st, _, html = _fetch(host, port, "/", timeout)
    if html:
        found += extract_paths(html)
        for src in SCRIPT_RE.findall(html)[:max_js]:
            if src.startswith("//") or src.startswith("http") and host not in src:
                continue
            path = "/" + src.lstrip("/").split("?")[0] if not src.startswith("/") else src.split("?")[0]
            st2, _, js = _fetch(host, port, path, timeout)
            if js:
                files += 1
                found += extract_paths(js)
    uniq, seen = [], set()
    for p in found:
        p = p.split("?")[0].rstrip("/") or "/"
        if p not in seen:
            seen.add(p)
            uniq.append(p)
    return {"endpoints": uniq[:80], "via": "html+js",
            "note": (f"从页面与 {files} 个外链脚本里抽到的字面路径" if files else "从页面（含内联脚本）里抽到的字面路径")
                    + "；只有路径没有方法，未调用验证，只登记为候选"}


# ==================== 路径收集：从真实流量（HAR）反推（L4） ====================
UUID_RE = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
HEX_RE = re.compile(r"^[0-9a-fA-F]{16,}$")


def _template(path: str) -> str:
    """把会变的那一段抽象成参数：/claim/CLM-2026-1208 → /claim/{id}。
    这是 APIDrain3 / LogCluster 那套 URL 模板挖掘的最小实现。"""
    segs = path.split("/")
    for i, s in enumerate(segs):
        if not s:
            continue
        if re.fullmatch(r"\d+", s):
            segs[i] = "{id}"
        elif UUID_RE.match(s):
            segs[i] = "{uuid}"
        elif DATE_RE.match(s):
            segs[i] = "{date}"
        elif HEX_RE.match(s):
            segs[i] = "{hash}"
        elif re.search(r"\d", s) and re.search(r"[-_A-Za-z]", s):
            segs[i] = "{id}"
    return "/".join(segs)


def from_har(har: dict, *, host: str = "", limit: int = 500) -> dict:
    """HAR / mitmproxy 导出的请求列表 → 路径模板清单（按出现次数聚合）。"""
    from urllib.parse import parse_qs, urlparse
    entries = (((har or {}).get("log") or {}).get("entries")) or []
    if isinstance(entries, str):
        entries = []
    agg: dict[tuple, dict] = {}
    hosts: dict[str, int] = {}
    for e in entries[:2000]:
        req = e.get("request") or {}
        url = req.get("url") or ""
        if not url.startswith(("http://", "https://")):
            continue
        p = urlparse(url)
        if host and p.hostname != host:
            continue
        hosts[p.hostname] = hosts.get(p.hostname, 0) + 1
        method = (req.get("method") or "GET").upper()
        tmpl = _template(p.path or "/")
        key = (method, tmpl)
        rec = agg.get(key) or {"method": method, "template": tmpl, "count": 0,
                               "status": set(), "sample": p.path, "query": set(),
                               "port": p.port or (443 if p.scheme == "https" else 80)}
        rec["count"] += 1
        st = ((e.get("response") or {}).get("status"))
        if st:
            rec["status"].add(int(st))
        for q in parse_qs(p.query).keys():
            rec["query"].add(q)
        agg[key] = rec
    items = [{**v, "status": sorted(v["status"]), "query": sorted(v["query"])}
             for v in agg.values()]
    items.sort(key=lambda x: -x["count"])
    return {"hosts": sorted(hosts.items(), key=lambda x: -x[1])[:5],
            "endpoints": items[:limit], "total": len(items)}


def endpoints_to_contracts(asset: dict, endpoints: list[dict]) -> list[dict]:
    """把流量/抽取出来的路径变成契约草案（参数标待补，不编）。"""
    from . import ingest
    host, port = asset["host"], asset["port"]
    prefix = f"flow_{host.replace('.', '')}_{port}"
    out = []
    for e in endpoints:
        path = e.get("template") or e.get("path") or "/"
        cls = [s for s in path.strip("/").split("/") if not s.startswith("{")]
        obj = cls[0] if cls else "root"
        act = cls[-1] if len(cls) > 1 else (cls[0] if cls else "root")
        fields = [{"name": q, "required": False, "description": "来自流量 query 参数（示例值待补）"}
                  for q in (e.get("query") or [])]
        try:
            c = ingest.from_form({
                "prefix": prefix, "object": obj, "action": act,
                "method": e.get("method") or "GET", "path": path,
                "domain_cn": f"流量发现 {host}:{port}",
                "title": f"{obj}·{act}", "owner": "资产发现",
                "desc": f"来自真实流量的路径模板（样本 {e.get('count') or 1} 次，"
                        f"状态 {','.join(map(str, e.get('status') or [])) or '未知'}）",
                "fields": fields,
            })
            out.append(c)
        except Exception:
            continue
    return out
