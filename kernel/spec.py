"""参数规格 v2 —— 把「输入格式」从一句描述升级成能校验的 schema。

旧 catalog 的参数是模板填的（"amount，可留空按上下文推断"），这种描述等于没写：
模型不知道填什么、网关不知道验什么、出错也不知道谁错。

v2 每个字段至少要有：
    type      string|integer|number|boolean|array|object
    required  必填（从 required 列表来）
    desc      人话说明（给模型看的，别写"可留空按上下文推断"）
    example   一个真能用的值；给不出就留 None，并计入 lint 的待补，不假装有
    + pattern/format/enum/minimum... 能约束就约束

边界：这里只补「格式」，不猜「业务」。字段语义要靠接入方（OpenAPI / 人工表单）给。
"""
from __future__ import annotations

TYPES = {"string", "integer", "number", "boolean", "array", "object"}
FORMATS = {"date", "date-time", "money", "code", "enum"}

# 已知业务字段 → 真实格式。演示库里这些值是真的，所以示例也给真的。
KNOWN: dict[str, dict] = {
    "claim_id": {"type": "string", "pattern": r"^CLM-\d{4}-\d{4}$", "example": "CLM-2026-1208", "desc": "报销单号"},
    "claim_no": {"type": "string", "pattern": r"^CLM-\d{4}-\d{4}$", "example": "CLM-2026-1208", "desc": "报销单号"},
    "project_id": {"type": "string", "pattern": r"^P-\d{4}$", "example": "P-8821", "desc": "项目编码"},
    "project_code": {"type": "string", "pattern": r"^P-\d{4}$", "example": "P-8821", "desc": "项目编码"},
    "cost_center": {"type": "string", "pattern": r"^CC-\d{4}$", "example": "CC-3302", "desc": "成本中心编码"},
    "budget_subject": {"type": "string", "pattern": r"^\d{4}$", "example": "6602", "desc": "预算科目编码"},
    "profit_center": {"type": "string", "pattern": r"^PC-\d{3}$", "example": "PC-201", "desc": "利润中心编码"},
    "budget_id": {"type": "string", "pattern": r"^BUD-\d{4}-Q\d-", "example": "BUD-2026-Q4-MKT", "desc": "预算编码"},
    "employee_id": {"type": "string", "pattern": r"^E\d{5}$", "example": "E10086", "desc": "员工号"},
    "invoice_id": {"type": "string", "example": "INV-2026-0001", "desc": "发票号"},
    "approval_id": {"type": "string", "example": "AP-20261208-01", "desc": "审批实例号"},
    "travel_request_id": {"type": "string", "pattern": r"^TR-\d{4}-\d{4}$", "example": "TR-2026-1201", "desc": "出差申请单号"},
    "amount": {"type": "number", "minimum": 0, "format": "money", "example": 3380, "desc": "金额（元）"},
    "limit": {"type": "integer", "minimum": 1, "maximum": 200, "example": 20, "desc": "返回条数上限"},
    "offset": {"type": "integer", "minimum": 0, "example": 0, "desc": "分页偏移"},
    "reason": {"type": "string", "minLength": 4, "example": "项目成本需归属到华东渠道拓展，补充成本中心", "desc": "操作原因，写操作必填"},
    "business_type": {"type": "string", "example": "项目成本归属变更", "desc": "审批事项类型"},
    "to": {"type": "string", "example": "E10086", "desc": "接收人（员工号或群 ID）"},
    "content": {"type": "string", "minLength": 8, "example": "请确认 CLM-2026-1208 的成本中心已补齐，审批通过后我将提交", "desc": "通知正文"},
    "status": {"type": "string", "enum": ["draft", "pending", "approved", "rejected", "submitted", "archived"], "example": "pending", "desc": "单据状态"},
    "date_from": {"type": "string", "format": "date", "example": "2026-11-01", "desc": "开始日期 YYYY-MM-DD"},
    "date_to": {"type": "string", "format": "date", "example": "2026-12-08", "desc": "结束日期 YYYY-MM-DD"},
    "keyword": {"type": "string", "example": "华东渠道", "desc": "关键词"},
    "page": {"type": "integer", "minimum": 1, "example": 1, "desc": "页码"},
    "remark": {"type": "string", "example": "按财务共享中心要求补齐", "desc": "备注"},
}

SUFFIX_GUESS = (("_id", "主键"), ("_no", "单号"), ("_code", "编码"), ("_at", "时间"),
                ("_by", "操作人"), ("_count", "数量"), ("_date", "日期"))

# 通用字段：语义跨行业一致，示例给真值
GENERIC = {
    "period": {"type": "string", "pattern": r"^\d{4}-\d{2}$", "example": "2026-11", "desc": "会计期间 YYYY-MM"},
    "category": {"type": "string", "example": "差旅", "desc": "类别"},
    "result": {"type": "string", "example": "pass", "desc": "结果/结论"},
    "level": {"type": "string", "example": "P6", "desc": "级别"},
    "name": {"type": "string", "example": "华东渠道拓展", "desc": "名称"},
    "city": {"type": "string", "example": "上海", "desc": "城市"},
    "role": {"type": "string", "example": "项目经理", "desc": "角色"},
    "start_date": {"type": "string", "format": "date", "example": "2026-11-28", "desc": "开始日期"},
    "deadline": {"type": "string", "format": "date", "example": "2026-12-15", "desc": "截止日期"},
    "purpose": {"type": "string", "example": "华东渠道客户拜访", "desc": "用途"},
    "report_type": {"type": "string", "example": "月度费用分析", "desc": "报表类型"},
    "executed": {"type": "boolean", "example": True, "desc": "是否已执行"},
    "days": {"type": "integer", "minimum": 0, "example": 3, "desc": "天数"},
    "quantity": {"type": "integer", "minimum": 0, "example": 5, "desc": "数量"},
    "delta": {"type": "number", "example": 1200, "desc": "变动值"},
    "delta_amount": {"type": "number", "format": "money", "example": 12400, "desc": "变动金额（元）"},
    "abnormal_count": {"type": "integer", "minimum": 0, "example": 2, "desc": "异常条数"},
    "requester": {"type": "string", "example": "E10086", "desc": "申请人（员工号）"},
    "payee": {"type": "string", "example": "上海某某科技有限公司", "desc": "收款方"},
    "vendor": {"type": "string", "example": "上海某某科技有限公司", "desc": "供应商"},
    "counterparty": {"type": "string", "example": "上海某某科技有限公司", "desc": "交易对手"},
    "leave_type": {"type": "string", "enum": ["annual", "sick", "personal", "marriage"], "example": "annual", "desc": "假别"},
    "seal_type": {"type": "string", "enum": ["official", "contract", "finance", "legal"], "example": "contract", "desc": "印章类型"},
    "clause_type": {"type": "string", "example": "responsibility", "desc": "条款类型"},
    "milestone": {"type": "string", "example": "M2-渠道签约", "desc": "里程碑"},
    "subject_code": {"type": "string", "pattern": r"^\d{4}$", "example": "6602", "desc": "科目编码"},
}

# 系统主键前缀：示例是占位（接入时用真实值替换），但格式（类型）已写清
PREFIX = {
    "customer": "CUS", "contract": "CTR", "org": "ORG", "po": "PO", "asset": "AST",
    "voucher": "VCH", "adjustment": "ADJ", "opportunity": "OPP", "payment": "PAY",
    "vendor": "VND", "requisition": "REQ", "ticket": "TCK", "declaration": "DEC",
    "position": "POS", "occupation": "OCC", "transfer": "TRF", "loan": "LN",
    "request": "REQ", "entry": "ENT", "report": "RPT", "forecast": "FCT", "rfq": "RFQ",
    "receipt": "RCP", "acceptance": "ACC", "match": "MTC", "clause": "CLS", "seal": "SEAL",
    "performance": "PRF", "leave": "LV", "change": "CHG", "system": "SYS", "invoice": "INV",
}


def _placeholder(name: str) -> dict:
    """主键/单号/编码类：格式写清，示例标 placeholder 让人换成真值。"""
    stem = name.rsplit("_", 1)[0] if "_" in name else name
    pre = PREFIX.get(stem, stem[:3].upper() or "ID")
    if name.endswith("_id"):
        ex, pat = f"{pre}-100001", rf"^{pre}-\d{{6}}$"
    elif name.endswith("_no"):
        ex, pat = f"{pre}-0001", rf"^{pre}-\d{{4}}$"
    elif name.endswith("_code"):
        ex, pat = f"{pre}-001", rf"^{pre}-\d{{3}}$"
    else:
        ex, pat = f"{pre}-100001", None
    out = {"type": "string", "desc": name + "（系统主键）", "example": ex, "placeholder": True}
    if pat:
        out["pattern"] = pat
    return out


def infer(name: str, *, desc: str = "", typ: str = "string") -> dict:
    """名字 → 规格。顺序：KNOWN（真值）→ GENERIC（真值）→ 主键占位 → 保守空。"""
    if name in KNOWN:
        out = dict(KNOWN[name])
        if desc and desc != out.get("desc"):
            out["desc"] = desc
        return out
    if name in GENERIC:
        out = dict(GENERIC[name])
        if desc:
            out["desc"] = desc
        return out
    if name.endswith(("_id", "_no", "_code")) or name in ("id", "key"):
        return _placeholder(name)
    # 语义后缀兜底：格式能确定的就定死，别留"随便填"
    if name.endswith("_level") or name == "level":
        return {"type": "string", "example": "P6", "desc": "级别"}
    if name.endswith(("_date", "due_date")) or name in ("due_date",):
        return {"type": "string", "format": "date", "example": "2026-12-15", "desc": name + " YYYY-MM-DD"}
    if name.endswith(("_amount", "_pay", "_price", "_cost")) or name in ("debit", "credit", "net_pay"):
        return {"type": "number", "format": "money", "minimum": 0, "example": 3380, "desc": name + "（元）"}
    if name.endswith(("_hours", "_count", "_qty", "_num")) or name in ("hours", "cycle"):
        return {"type": "integer", "minimum": 0, "example": 8, "desc": name}
    if name.endswith(("_type", "_status", "_flag")):
        return {"type": "string", "example": "default", "placeholder": True, "desc": name + "（枚举值需接入方补）"}
    if typ not in TYPES:
        typ = "string"
    # 格式没登记也要给一个能过校验的占位示例：留空等于"没写"，模型只能瞎猜
    base = {"string": "待填", "integer": 1, "number": 0, "boolean": True,
            "array": [], "object": {}}.get(typ, "待填")
    out = {"type": typ, "example": base, "placeholder": True,
           "desc": (desc or name) + "（格式未登记，示例为占位）"}
    return out


def normalize_field(name: str, raw: dict, required: bool) -> dict:
    """把接入方给的原始字段（OpenAPI / 表单）规整成 v2 字段。"""
    if not isinstance(raw, dict):
        raw = {"type": "string"}
    typ = raw.get("type") or ("object" if raw.get("properties") else "string")
    f = infer(name, desc=raw.get("description") or raw.get("desc") or "", typ=typ)
    for k in ("pattern", "format", "enum", "minimum", "maximum", "minLength", "maxLength",
              "items", "default"):
        if raw.get(k) is not None:
            f[k] = raw[k]
    if raw.get("example") is not None:
        f["example"] = raw["example"]
    elif raw.get("examples"):
        ex = raw["examples"]
        f["example"] = ex[0] if isinstance(ex, list) and ex else ex
    f["required"] = bool(required)
    return f


def upgrade(contract: dict) -> dict:
    """把旧契约的 params 升级成 v2（不改 id/风险/路径，只补格式）。"""
    p = dict(contract.get("params") or {})
    props = p.get("properties") or {}
    req = set(p.get("required") or [])
    new_props, missing, placeholders = {}, [], []
    for name, raw in props.items():
        f = normalize_field(name, raw, name in req)
        if f.get("example") is None:
            missing.append(name)
        elif f.get("placeholder"):
            placeholders.append(name)
        new_props[name] = f
    if "reason" not in new_props and contract.get("risk") in ("write", "approve"):
        f = normalize_field("reason", {"description": "操作原因，写操作必填"}, True)
        new_props["reason"] = f
        req.add("reason")
    c2 = dict(contract)
    c2["params"] = {"type": "object", "properties": new_props, "required": sorted(req)}
    c2["params_version"] = "v2"
    c2["spec_missing_example"] = missing
    c2["spec_placeholder_example"] = placeholders
    return c2


def lint(contract: dict) -> list[str]:
    """一份契约的格式是否够用。空表示可接入。"""
    errs = []
    p = contract.get("params") or {}
    props = p.get("properties") or {}
    req = p.get("required") or []
    for name in req:
        if name not in props:
            errs.append(f"required 里的 {name} 没有定义")
    for name, f in props.items():
        if f.get("type") not in TYPES:
            errs.append(f"{name} type 非法: {f.get('type')}")
        if f.get("required") and f.get("example") is None and f.get("enum") is None:
            errs.append(f"{name} 必填但没有 example（模型只能猜，等于格式没写）")
        if f.get("format") and f["format"] not in FORMATS:
            errs.append(f"{name} format 未登记: {f['format']}")
        if f.get("type") == "string" and f.get("minLength") is None and name in ("reason", "content"):
            errs.append(f"{name} 应设 minLength，避免空转")
    return errs
