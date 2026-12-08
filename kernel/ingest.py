"""接入器 —— 把「已有的接口」导成契约，而不是让人手抄一遍。

三种来源：
    OpenAPI 3 / Swagger 2   有 spec 的系统（现代网关、Spring Boot、FastAPI 都吐这个）
    字段表单                没有 spec 的老系统（人工填字段，仍能生成可用契约）
    批量 JSON               接入方自己整理好的一批（直接规整 + 体检）

原则：**抽不出来的字段就标待补，不编 example**。导入之后每个字段都能过 lint 才算可用，
否则报告里点名是谁缺什么 —— 接入是"能干活"，不是"导进来放着"。
"""
from __future__ import annotations

import re

from . import contracts as C
from . import spec

HTTP = {"get", "post", "put", "patch", "delete"}


# ---------- 工具 ----------
def _ref(doc: dict, node):
    """只解一层/多层 $ref，够覆盖 Swagger 3 的常规写法。"""
    seen = 0
    while isinstance(node, dict) and "$ref" in node and seen < 8:
        parts = node["$ref"].lstrip("#/").split("/")
        cur = doc
        for p in parts:
            cur = cur.get(p, {}) if isinstance(cur, dict) else {}
        node = cur
        seen += 1
    return node


def _slug(s: str) -> str:
    """域/前缀：统一小写，便于做 id 前缀。"""
    s = re.sub(r"[^a-zA-Z0-9_]+", "_", s or "").strip("_").lower()
    return s or "api"


def _part(s: str) -> str:
    """对象/动作：保留原大小写（operationId 是接入方的权威命名，别改）。"""
    s = re.sub(r"[^a-zA-Z0-9_]+", "_", s or "").strip("_")
    return s or "api"


def _json_schema_to_params(doc: dict, schema: dict) -> tuple[dict, list[str]]:
    """JSON Schema → v2 params。返回 (params, 待补字段)。"""
    schema = _ref(doc, schema) or {}
    props = schema.get("properties") or {}
    req = schema.get("required") or []
    out, missing = {}, []
    for name, raw in props.items():
        raw = _ref(doc, raw) or {}
        typ = raw.get("type")
        if typ == "array" and raw.get("items"):
            item = _ref(doc, raw["items"]) or {}
            typ = "string" if item.get("type") in (None, "string") else "array"
            if typ == "array":
                raw = {**raw, "items": item}
        f = spec.normalize_field(name, raw, name in req)
        if f.get("example") is None:
            missing.append(name)
        out[name] = f
    return {"type": "object", "properties": out, "required": list(req)}, missing


def _guess_risk(method: str, path: str) -> tuple[str, bool]:
    low = (path or "").lower()
    if re.search(r"(approve|authorize|signoff|review)", low):
        return "approve", True
    if method == "get":
        return "read", False
    return "write", False


# ---------- OpenAPI / Swagger ----------
def from_openapi(doc: dict, *, prefix: str = "", owner: str = "", domain_cn: str = "") -> list[dict]:
    info = doc.get("info") or {}
    prefix = prefix or _slug(info.get("title") or "ext")
    out = []
    for path, item in (doc.get("paths") or {}).items():
        if not isinstance(item, dict):
            continue
        base = item.get("parameters") or []
        for method, op in item.items():
            if method.lower() not in HTTP or not isinstance(op, dict):
                continue
            tags = op.get("tags") or []
            obj = _part(tags[0]) if tags else _slug(path.strip("/").split("/")[0])
            act = _part(op.get("operationId") or (path.strip("/").split("/")[-1] or method))
            env = op.get("deprecated")
            risk, human = _guess_risk(method.lower(), path)
            params: dict = {"type": "object", "properties": {}, "required": []}
            missing: list[str] = []

            # OpenAPI 3 requestBody
            rb = _ref(doc, op.get("requestBody") or {})
            for media, mt in ((rb.get("content") or {}).items() if rb else []):
                sch = _ref(doc, (mt or {}).get("schema") or {})
                p2, m2 = _json_schema_to_params(doc, sch)
                params["properties"].update(p2["properties"])
                params["required"] = sorted(set(params["required"]) | set(p2["required"]))
                missing += m2

            # Swagger 2 body / query / path
            for prm in list(base) + list(op.get("parameters") or []):
                prm = _ref(doc, prm) or {}
                loc = prm.get("in")
                name = prm.get("name")
                if not name:
                    continue
                if loc == "body":
                    p2, m2 = _json_schema_to_params(doc, prm.get("schema") or {})
                    params["properties"].update(p2["properties"])
                    params["required"] = sorted(set(params["required"]) | set(p2["required"]))
                    missing += m2
                    continue
                raw = {"type": prm.get("type"), "description": prm.get("description"),
                       "enum": prm.get("enum"), "format": prm.get("format")}
                f = spec.normalize_field(name, raw, bool(prm.get("required")))
                if f.get("example") is None:
                    missing.append(name)
                params["properties"][name] = f
                if prm.get("required"):
                    params["required"] = sorted(set(params["required"]) | {name})

            if risk != "read" and "reason" not in params["properties"]:
                params["properties"]["reason"] = spec.normalize_field(
                    "reason", {"description": "操作原因，写操作必填"}, True)
                params["required"] = sorted(set(params["required"]) | {"reason"})

            out.append({
                "id": f"{prefix}.{obj}.{act}", "name": act, "domain": prefix,
                "domain_cn": domain_cn or prefix, "object": obj, "object_key": obj,
                "action": act, "action_cn": act, "title": (op.get("summary") or act)[:40],
                "desc": (op.get("description") or op.get("summary") or "")[:200],
                "method": method.upper(), "path": path, "risk": risk, "needs_human": human,
                "idempotent": method.lower() in ("get", "put", "delete"),
                "scopes": [f"{prefix}:{risk}"], "params": params,
                "returns": {"ok": True, "data": "对象或列表", "source": prefix},
                "compensation": ("人工回滚并留痕" if risk == "write" else None),
                "sla_ms": 500, "owner": owner or "", "version": "v1",
                "deprecated": bool(env), "params_version": "v2",
                "spec_missing_example": sorted(set(missing)),
                "source_kind": "openapi",
            })
    return out


# ---------- 字段表单 ----------
def from_form(form: dict) -> dict:
    """人工填一张表，给没有 spec 的老系统。form 结构见 README「接入」一节。"""
    for k in ("object", "action", "method", "path"):
        if not form.get(k):
            raise ValueError(f"form 缺 {k}")
    prefix = _slug(form.get("prefix") or "custom")
    obj, act = _part(form["object"]), _part(form["action"])
    risk, human = _guess_risk(form["method"].lower(), form["path"])
    risk = form.get("risk") or risk
    props, req, missing = {}, [], []
    for f in form.get("fields") or []:
        if not f.get("name"):
            raise ValueError("form.fields 每项要有 name")
        v = spec.normalize_field(f["name"], f, bool(f.get("required")))
        if v.get("example") is None:
            missing.append(f["name"])
        props[f["name"]] = v
        if f.get("required"):
            req.append(f["name"])
    if risk != "read" and "reason" not in props:
        props["reason"] = spec.normalize_field("reason", {"description": "操作原因，写操作必填"}, True)
        req.append("reason")
    return {
        "id": f"{prefix}.{obj}.{act}", "name": act, "domain": prefix,
        "domain_cn": form.get("domain_cn") or prefix, "object": obj, "object_key": obj,
        "action": act, "action_cn": form.get("action_cn") or act,
        "title": form.get("title") or f"{obj}·{act}", "desc": form.get("desc") or "",
        "method": form["method"].upper(), "path": form["path"], "risk": risk,
        "needs_human": bool(form.get("needs_human", human)),
        "idempotent": bool(form.get("idempotent", form["method"].lower() in ("get", "put", "delete"))),
        "scopes": [f"{prefix}:{risk}"], "params": {"type": "object", "properties": props,
                                                   "required": sorted(set(req))},
        "returns": {"ok": True, "data": "对象或列表", "source": prefix},
        "compensation": form.get("compensation"), "sla_ms": int(form.get("sla_ms") or 500),
        "owner": form.get("owner") or "", "version": form.get("version") or "v1",
        "params_version": "v2", "spec_missing_example": sorted(set(missing)),
        "source_kind": "form",
    }


# ---------- 合并 + 体检 ----------
def merge(existing: list[dict], incoming: list[dict]) -> tuple[list[dict], dict]:
    """按 id 合并；新增的 append，已有的按 incoming 覆盖（接入方是权威）。"""
    by = {c["id"]: c for c in existing}
    added, updated = [], []
    for c in incoming:
        if c["id"] in by:
            updated.append(c["id"])
        else:
            added.append(c["id"])
        by[c["id"]] = c
    return list(by.values()), {"added": added, "updated": updated, "total": len(by)}


def audit(catalog: list[dict]) -> dict:
    """导入后必跑：契约级 + 字段级问题清单，谁缺什么一眼看到。"""
    hard = C.validate(catalog)
    soft, per = [], {}
    for c in catalog:
        e = spec.lint(c)
        if e:
            per[c["id"]] = e
        soft += e
        if c.get("spec_missing_example"):
            per.setdefault(c["id"], []).append(
                "缺 example: " + ",".join(c["spec_missing_example"]))
    return {"contract_errors": hard, "spec_issues": soft, "by_contract": per,
            "missing_example_fields": sum(1 for c in catalog for _ in (c.get("spec_missing_example") or []))}

