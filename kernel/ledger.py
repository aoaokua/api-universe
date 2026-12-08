"""资产台账 CSV：导出 → 人工在 Excel 里标注 → 再导入。

这是「资产梳理」真正落地的地方：扫描和 HAR 只能给出机器能看见的证据，
"这条要不要接、叫什么名、归谁、接哪几个"是人的判断，必须能落到一张表上。
所以做成**可往返的表**（round-trip），三条规矩：

1. 有稳定指纹列（主机 + 端口 + 方法 + 路径），同一行重复导入不重复建；
2. 只有白名单列可编辑（是否接入 / 方法 / 路径 / 负责人 / 备注），
   证据列（来源、样本次数、状态码）导入时忽略——证据不能被手改；
3. 默认值按证据给：有方法（文档/流量）默认「接」，只有字面路径的默认「不接」等人确认。
"""
from __future__ import annotations

import csv
import hashlib
import io

from . import ingest, spec

READONLY = ("资产", "主机", "端口", "证据", "已知参数", "样本")
EDITABLE = ("方法", "路径", "是否接入", "负责人", "备注")
COLUMNS = ("资产", "主机", "端口", "证据") + ("方法", "路径") + ("已知参数", "样本") + \
          ("是否接入", "负责人", "备注")

VIA2SRC = {"doc": "openapi", "traffic": "traffic", "html+js": "js"}
TRUE = {"y", "yes", "1", "true", "是", "接", "接入", "注册"}
FALSE = {"n", "no", "0", "false", "否", "不接", "跳过"}
DEL = {"del", "delete", "remove", "删除", "下线", "x"}


def _asset_key(a: dict) -> str:
    return f"{a.get('host')}:{a.get('port')}" if a.get("port") else f"{a.get('host')}:flow"


def _flat(a: dict) -> list[dict]:
    """一只资产 → 若干端点行。文档/流量有方法，页面抽到的只有路径。"""
    el = a.get("endpoints_list") or {}
    via = el.get("via") or ""
    src = VIA2SRC.get(via, a.get("proto") or "unknown")
    out = []
    for e in (el.get("endpoints") or []):
        if isinstance(e, str):
            out.append({"method": "", "path": e, "query": [], "count": None, "status": []})
        else:
            out.append({"method": (e.get("method") or "").upper(),
                        "path": e.get("template") or e.get("path") or "",
                        "query": e.get("query") or [], "count": e.get("count"),
                        "status": e.get("status") or []})
    for r in out:
        r["source"] = src
        r["asset"] = _asset_key(a)
        r["host"], r["port"] = a.get("host"), a.get("port")
        r["proto"] = a.get("proto")
    return out


def rows(assets: list[dict]) -> list[dict]:
    out = []
    for a in assets:
        out += _flat(a)
    return out


def _sample(r: dict) -> str:
    if not r.get("count"):
        return ""
    st = ",".join(str(s) for s in (r.get("status") or []))
    return f"{st}×{r['count']}" if st else f"×{r['count']}"


def to_csv(assets: list[dict], existing: list[dict] | None = None) -> str:
    """导出。带 BOM + CRLF，Excel 直接双击不乱码。

    `是否接入` 的默认值**不按证据猜**：只有已经在目录里的才写 y（表示当前状态），
    其余一律 n——台账是给人做判断的，不是让机器替人勾。人工要接就改成 y。
    """
    have = {(c.get("domain"), c.get("path")): (c.get("method") or "") for c in (existing or [])}
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\r\n")
    w.writerow(COLUMNS)
    for r in rows(assets):
        dom = _prefix(r["host"], r["port"])
        method = r["method"] or have.get((dom, r["path"]), "")   # 已在目录的补上方法，行要能重复导
        in_catalog = (dom, r["path"]) in have
        w.writerow([r["asset"], r["host"], r["port"] or "", r["source"],
                    method, r["path"],
                    "、".join(r.get("query") or []), _sample(r),
                    "y" if in_catalog else "n", "", ""])
    return "\ufeff" + buf.getvalue()


def parse(text: str) -> tuple[list[dict], list[str]]:
    """读回来的台账。返回 (行, 表头问题)。"""
    text = (text or "").lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n")
    if not text.strip():
        return [], ["内容是空的"]
    reader = csv.DictReader(io.StringIO(text))
    head = [(h or "").strip() for h in (reader.fieldnames or [])]
    missing = [c for c in ("主机", "路径") if c not in head]
    if missing:
        return [], [f"表头缺 {missing}（要按导出的那份表头，别删列）"]
    out = []
    for i, raw in enumerate(reader, start=2):
        r = {k.strip(): (v or "").strip() for k, v in raw.items() if k}
        if not (r.get("路径") or r.get("方法")):
            continue
        r["_line"] = i
        out.append(r)
    return out, []


def _want(r: dict) -> bool:
    """只有明确标 y 才注册。留空不算（台账是人的判断，机器别替他勾）。"""
    return (r.get("是否接入") or "").strip().lower() in TRUE


def _split_path(path: str, method: str) -> tuple[str, str]:
    cls = [s for s in path.strip("/").split("/") if s and not s.startswith("{")]
    obj = cls[0] if cls else "root"
    act = cls[-1] if len(cls) > 1 else (cls[0] if cls else "root")
    return obj, f"{method.lower()}_{act}"


def _prefix(host: str, port) -> str:
    return f"led_{str(host).replace('.', '').replace(':', '')}_{port or 'flow'}"


def _base_id(host: str, port, method: str, path: str) -> str:
    obj, act = _split_path(path, method)
    return f"{_prefix(host, port)}.{obj}.{act}"


def deletions(rows_in: list[dict]) -> list[dict]:
    """台账里标了 del 的行 → 要下线的契约。

    方法可能为空（页面抽到的路径本来就没方法），所以匹配靠**域名前缀 + 路径**，
    不靠拼出来的 id 猜。
    """
    out = []
    for r in rows_in:
        if (r.get("是否接入") or "").strip().lower() not in DEL:
            continue
        path = (r.get("路径") or "").strip()
        if not path:
            continue
        host = (r.get("主机") or "").strip()
        port = (r.get("端口") or "").strip()
        method = (r.get("方法") or "").strip().upper()
        out.append({"prefix": _prefix(host, port), "path": path, "method": method,
                    "id": _base_id(host, port, method, path), "line": r.get("_line")})
    return out


def _h(*parts: str) -> str:
    return hashlib.sha1("|".join(parts).encode("utf-8")).hexdigest()[:6]


def to_contracts(rows_in: list[dict], existing: list[dict] | None = None) -> tuple[list[dict], list[dict]]:
    """台账行 → 契约。返回 (契约, 跳过清单+原因)。"""
    taken = {c["id"]: (c.get("method"), c.get("path")) for c in (existing or [])}
    made, skipped = [], []
    for r in rows_in:
        if not _want(r):
            skipped.append({"line": r.get("_line"), "path": r.get("路径"),
                            "why": "标了不接" if (r.get("是否接入") or "") else "没有方法，等人确认"})
            continue
        method = (r.get("方法") or "").strip().upper()
        path = (r.get("路径") or "").strip()
        if method not in ("GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"):
            skipped.append({"line": r.get("_line"), "path": path,
                            "why": f"方法不是 HTTP 动词：{method or '空'}"})
            continue
        if not path.startswith("/"):
            skipped.append({"line": r.get("_line"), "path": path, "why": "路径要以 / 开头"})
            continue
        host = (r.get("主机") or "unknown").strip()
        port = (r.get("端口") or "").strip()
        prefix = _prefix(host, port)
        obj, act = _split_path(path, method)
        fields = []
        for ph in [s[1:-1] for s in path.split("/") if s.startswith("{") and s.endswith("}")]:
            fields.append({"name": ph, "required": True, "description": f"路径参数（{ph}）"})
        for q in [x for x in (r.get("已知参数") or "").replace("，", "、").split("、") if x.strip()]:
            fields.append({"name": q.strip(), "required": False,
                           "description": "流量里出现过的 query 参数"})
        try:
            c = ingest.from_form({
                "prefix": prefix, "object": obj, "action": act,
                "method": method, "path": path,
                "domain_cn": f"台账接入 {host}:{port or 'flow'}",
                "title": r.get("备注") or f"{obj}·{path}",
                "owner": r.get("负责人") or "资产梳理",
                "desc": f"来自资产台账（证据 {r.get('证据') or '未知'}，样本 {r.get('样本') or '无'}）",
                "fields": fields,
            })
        except Exception as e:                        # 不吞原因
            skipped.append({"line": r.get("_line"), "path": path, "why": f"生成失败：{e}"})
            continue
        cid = c["id"]
        if cid in taken and tuple(taken[cid]) != (method, path):
            cid = f"{cid}_{_h(method, path)}"
        c["id"] = cid
        taken[cid] = (method, path)
        made.append(c)
    return made, skipped


def audit(contracts: list[dict]) -> dict:
    return ingest.audit(contracts)


def lint_all(contracts: list[dict]) -> list[tuple[str, list[str]]]:
    return [(c["id"], spec.lint(c)) for c in contracts if spec.lint(c)]
