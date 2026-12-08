# -*- coding: utf-8 -*-
"""
企业业务世界模拟器：让 1000 个接口里的关键十几个"真的有状态"，
其余按契约返回结构化模拟数据。目的是验证编排逻辑，不是替代真实系统。
"""
import json, time, threading, random, os

BASE = os.path.dirname(os.path.abspath(__file__))

# ------------------------------------------------------------------ 世界状态
def _init_state():
    return {
        "trace_id": f"TRC-{int(time.time()*1000)%1000000:06d}",
        "employee": {"employee_id": "E10086", "name": "张伟", "dept": "市场部", "level": "P7", "org_id": "ORG-MKT-01"},
        "travel_request": {"request_id": "TR-2026-1201", "employee_id": "E10086", "city": "上海",
                           "start_date": "2026-11-28", "end_date": "2026-12-01",
                           "purpose": "华东渠道客户拜访", "status": "approved"},
        "claim": {"claim_id": "CLM-2026-1208", "request_id": "TR-2026-1201", "employee_id": "E10086",
                  "amount": 3380, "project_id": "P-8821", "cost_center": None, "budget_subject": None,
                  "status": "draft", "invoice_count": 3},
        "project_local": {"project_id": "P-8821", "project_name": "华东渠道拓展",
                          "cost_center": None, "budget_subject": None, "manager": "李强"},
        "erp_b_project": {"P-8821": {"project_id": "P-8821", "project_name": "华东渠道拓展",
                                     "cost_center": "CC-3302", "budget_subject": "6602",
                                     "manager": "李强", "company_code": "1000", "status": "active"}},
        "budget": {"budget_id": "BUD-2026-Q4-MKT", "subject_code": "6602", "cost_center": "CC-3302",
                   "total": 200000, "executed": 187600, "available": 12400},
        "invoices": [
            {"invoice_no": "INV-1128-001", "type": "机票", "amount": 1860, "vendor": "东方航空", "date": "2026-11-28"},
            {"invoice_no": "INV-1128-002", "type": "出租车", "amount": 320, "vendor": "网约车平台", "date": "2026-11-28"},
            {"invoice_no": "INV-1130-003", "type": "住宿", "amount": 1200, "vendor": "上海某酒店", "date": "2026-11-30"},
        ],
        "policy": {"level": "P7", "city": "上海", "hotel_limit_per_night": 600,
                   "nights": 2, "air_class": "经济舱", "daily_allowance": 200},
        "approval": None,
        "messages": [],
        "actions": [],
        "scenario": "normal",
        "counters": {},
        "clock_hours": 0,
    }

_STATE = _init_state()
_LOCK = threading.RLock()

def reset(scenario="normal"):
    global _STATE
    with _LOCK:
        _STATE = _init_state()
        _STATE["scenario"] = scenario
    return snapshot()

def set_approval(decision):
    """模拟审批人在 IM 卡片上点同意/驳回（外部信号，不是 Agent 自己批的）"""
    with _LOCK:
        if not _STATE["approval"]:
            return {"ok": False, "error": "尚无审批实例"}
        a = _STATE["approval"]
        a["status"] = decision
        for node in a["chain"]:
            node["status"] = decision
        a["decided_by"] = "人工审批（演示）"
        return {"ok": True, "approval_id": a["approval_id"], "status": a["status"]}

def snapshot():
    with _LOCK:
        s = _STATE
        return {
            "claim": dict(s["claim"]),
            "project": dict(s["project_local"]),
            "budget": dict(s["budget"]),
            "approval": dict(s["approval"]) if s["approval"] else None,
            "approval_available": bool(s["approval"]),
            "messages": len(s["messages"]),
            "actions": len(s["actions"]),
            "clock_hours": s["clock_hours"],
            "scenario": s["scenario"],
            "trace_id": s["trace_id"],
        }

# ------------------------------------------------------------------ 工具行为
def _ok(data, system="模拟系统", ms=None):
    return {"ok": True, "data": data, "source": system, "trace": _STATE["trace_id"]}, ms

def _err(code, msg, system="模拟系统", http=503):
    return {"ok": False, "error": {"code": code, "message": msg}, "source": system, "http_status": http}, 220

def _bump(name):
    with _LOCK:
        _STATE["counters"][name] = _STATE["counters"].get(name, 0) + 1
        return _STATE["counters"][name]

def _log(tool, args, result):
    with _LOCK:
        _STATE["actions"].append({"tool": tool, "args": args})

# ---- 关键工具（有状态）
def _claim_validate(args):
    s = _STATE
    gaps = []
    if not s["claim"].get("cost_center"):
        gaps.append({"type": "missing_field", "field": "cost_center",
                     "reason": "报销单未填成本中心；项目 P-8821 的本地主数据缺该字段，权威源在 ERP-B",
                     "suggest_tool": "common.project_master.detail"})
        gaps.append({"type": "cross_dept_approval",
                     "reason": "从 ERP-B 回填项目成本归属属于跨部门变更，需项目经理李强 + 财务BP王敏审批",
                     "suggest_tool": "common.approval.create"})
    if s["approval"] and s["approval"]["status"] != "approved":
        gaps.append({"type": "pending_approval", "approval_id": s["approval"]["approval_id"],
                     "reason": f"审批当前状态 {s['approval']['status']}，需等待或催办",
                     "suggest_tool": "common.approval.query"})
    avail = s["budget"]["available"]
    if avail < s["claim"]["amount"]:
        gaps.append({"type": "budget_short", "reason": f"预算可用 {avail} 元，低于报销金额 {s['claim']['amount']} 元，需调剂或特批",
                     "suggest_tool": "budget.transfer.create"})
    ready = len(gaps) == 0
    return _ok({"claim_id": s["claim"]["claim_id"], "ready": ready, "gaps": gaps,
                "checked": {"invoice_count": s["claim"]["invoice_count"], "policy": "pass",
                            "budget_available": avail, "amount": s["claim"]["amount"]},
                "conclusion": "可提交" if ready else f"存在 {len(gaps)} 项前置缺口"}, "费控系统", 120)

def _project_detail(args):
    s = _STATE
    pid = args.get("project_id", "P-8821")
    n = _bump("project_detail")
    if s["scenario"] == "timeout" and n <= 1:
        return _err("ERP_B_TIMEOUT", f"ERP-B 连接超时（第 {n} 次），建议重试", "ERP-B 项目主数据", 503)
    local = s["project_local"]
    if local.get("cost_center"):
        return _ok({"project_id": pid, "project_name": local["project_name"],
                    "cost_center": local["cost_center"], "budget_subject": local["budget_subject"],
                    "source_system": "费控本地主数据", "authority": False}, "费控系统", 95)
    erp = s["erp_b_project"].get(pid, {})
    if not erp:
        return _err("PROJECT_NOT_FOUND", f"项目 {pid} 在两个系统中均不存在", "ERP-B", 404)
    return _ok({**erp, "source_system": "ERP-B 项目主数据", "authority": True,
                "note": "该字段以 ERP-B 为权威源，回填需审批"}, "ERP-B 项目主数据", 410)

def _project_update(args):
    s = _STATE
    pid = args.get("project_id", "P-8821")
    cc = args.get("cost_center")
    if not cc:
        return _err("MISSING_ARG", "cost_center 必填", "费控系统", 400)
    s["project_local"]["cost_center"] = cc
    s["project_local"]["budget_subject"] = args.get("budget_subject", "6602")
    s["claim"]["cost_center"] = cc
    s["claim"]["budget_subject"] = args.get("budget_subject", "6602")
    return _ok({"project_id": pid, "updated": ["cost_center", "budget_subject"],
                "cost_center": cc, "budget_subject": args.get("budget_subject", "6602"),
                "status": "updated", "written_by": "agent", "reason": args.get("reason", "跨系统回填")}, "费控系统", 180)

def _project_query(args):
    s = _STATE
    n = _bump("project_query")
    if s["scenario"] == "timeout" and n <= 1:
        return _err("ERP_B_TIMEOUT", f"ERP-B 连接超时（第 {n} 次），建议重试", "ERP-B 项目主数据", 503)
    local = s["project_local"]
    rows = [{"project_id": local["project_id"], "project_name": local["project_name"],
             "manager": local["manager"], "cost_center": local.get("cost_center"),
             "budget_subject": local.get("budget_subject"), "status": "active"}]
    return _ok({"items": rows, "total": 1}, "费控系统", 90)

def _budget_detail(args):
    s = _STATE
    return _ok({"subject_code": args.get("subject_code", "6602"), "subject_name": "市场推广费",
                "budget_id": s["budget"]["budget_id"], "total": s["budget"]["total"],
                "executed": s["budget"]["executed"], "available": s["budget"]["available"],
                "period": "2026-Q4", "control_level": "严格"}, "预算系统", 160)

def _approval_create(args):
    s = _STATE
    if s["approval"]:
        return _ok({"approval_id": s["approval"]["approval_id"], "status": s["approval"]["status"],
                    "note": "已存在审批实例，按幂等返回"}, "OA 审批", 90)
    aid = f"APR-2026-{random.randint(1000,9999)}"
    s["approval"] = {"approval_id": aid, "business_type": args.get("business_type", "项目成本归属变更"),
                     "business_id": args.get("business_id", s["claim"]["claim_id"]),
                     "chain": [{"name": "李强", "role": "项目经理", "status": "pending"},
                               {"name": "王敏", "role": "财务BP", "status": "pending"}],
                     "status": "pending", "hours_waiting": 0, "urged": 0, "escalated": False}
    return _ok({"approval_id": aid, "status": "pending", "needs_human": True, "chain": s["approval"]["chain"],
                "message": "审批已发起，等待李强与王敏处理"}, "OA 审批", 260)

def _approval_query(args):
    s = _STATE
    if not s["approval"]:
        return _err("NO_APPROVAL", "尚无审批实例", "OA 审批", 404)
    a = s["approval"]
    # 允许只按业务单据查：真实系统由业务主键解析出唯一实例
    aid = (args or {}).get("approval_id") or (args or {}).get("business_id")
    if aid and aid != a["approval_id"] and aid != a.get("business_id"):
        return _err("NOT_FOUND", f"未找到审批实例 {aid}", "OA 审批", 404)
    a["hours_waiting"] += 8
    s["clock_hours"] = a["hours_waiting"]
    if a["status"] == "pending":
        if s["scenario"] == "reject" and a["hours_waiting"] >= 8:
            a["status"] = "rejected"
            a["chain"][1]["status"] = "rejected"
            a["comment"] = "预算科目与项目归属不一致，请补充说明后重提"
        elif s["scenario"] == "auto_approve" and a["hours_waiting"] >= 8:
            a["status"] = "approved"
            a["chain"][0]["status"] = "approved"
            a["chain"][1]["status"] = "approved"
    return _ok({"approval_id": a["approval_id"], "status": a["status"],
                "hours_waiting": a["hours_waiting"], "chain": a["chain"],
                "comment": a.get("comment", ""),
                "needs_human": a["status"] == "pending"}, "OA 审批", 110)

def _approval_urge(args):
    s = _STATE
    if not s["approval"]:
        return _err("NO_APPROVAL", "尚无审批实例", "OA 审批", 404)
    level = int(args.get("level", 1))
    s["approval"]["urged"] += 1
    if level >= 2:
        s["approval"]["escalated"] = True
    return _ok({"approval_id": s["approval"]["approval_id"], "urged": True, "level": level,
                "target": "李强（项目经理）→ 王敏（财务BP）" if level >= 2 else "李强（项目经理）",
                "message": "已升级至上级审批人" if level >= 2 else "已向当前待办人催办"}, "OA 审批", 140)

def _notify_create(args):
    s = _STATE
    msg = {"message_id": f"MSG-{len(s['messages'])+1:04d}",
           "receiver": args.get("receiver", "张伟"),
           "channel": "IM",
           "text": args.get("text", "业务提醒")}
    s["messages"].append(msg)
    return _ok(msg, "消息中心", 75)

def _claim_submit(args):
    s = _STATE
    if not s["claim"].get("cost_center"):
        return _err("PRECHECK_FAILED", "报销单仍缺成本中心，不可提交", "费控系统", 409)
    if not s["approval"] or s["approval"]["status"] != "approved":
        return _err("APPROVAL_REQUIRED", "跨部门变更审批未通过，不可提交", "费控系统", 409)
    if s["budget"]["available"] < s["claim"]["amount"]:
        return _err("BUDGET_SHORT", "预算不足，不可提交", "费控系统", 409)
    s["claim"]["status"] = "submitted"
    s["budget"]["available"] -= s["claim"]["amount"]
    s["budget"]["executed"] += s["claim"]["amount"]
    cert = f"VCH-{random.randint(100000,999999)}"
    return _ok({"claim_id": s["claim"]["claim_id"], "status": "submitted", "serial": f"SUB-{random.randint(10000,99999)}",
                "voucher": cert, "message": "已提交费控并生成凭证，进入财务复核"}, "费控系统", 320)

def _claim_archive(args):
    s = _STATE
    return _ok({"claim_id": s["claim"]["claim_id"], "archive_id": f"ARC-{random.randint(10000,99999)}",
                "evidence_chain": ["readiness_check", "project_master_fetch", "approval", "submit"],
                "status": "archived"}, "电子档案", 260)

def _claim_detail(args):
    s = _STATE
    return _ok({"claim_id": s["claim"]["claim_id"], "amount": s["claim"]["amount"],
                "project_id": s["claim"]["project_id"], "cost_center": s["claim"]["cost_center"],
                "status": s["claim"]["status"], "invoice_count": s["claim"]["invoice_count"],
                "travel": s["travel_request"]}, "费控系统", 85)

def _claim_update(args):
    """在报销单上补字段：成本中心、预算科目。真实系统里这是草稿态的常规操作。"""
    s = _STATE
    c = s["claim"]
    if c["status"] not in ("draft",):
        return _err("BAD_STATE", f"报销单状态为 {c['status']}，只有草稿可修改")
    changed = []
    for f in ("cost_center", "budget_subject"):
        if args.get(f) and c.get(f) != args[f]:
            c[f] = args[f]
            changed.append(f)
    if not changed:
        return _err("NO_CHANGE", "没有传入需要变更的字段（cost_center / budget_subject）")
    return _ok({"claim_id": c["claim_id"], "updated": changed,
                "cost_center": c.get("cost_center"), "budget_subject": c.get("budget_subject"),
                "reason": args.get("reason", "")}, "费控报销·财务共享平台组")

def _claim_cancel(args):
    """作废报销单并释放预算占用——失败路径的补偿动作"""
    st = _STATE
    c = st["claim"]
    if c["status"] in ("archived", "cancelled"):
        return _err("BAD_STATE", f"单据已是 {c['status']}，不能重复作废")
    c["status"] = "cancelled"
    amt = c["amount"]
    st["budget"]["available"] += amt
    st["budget"]["executed"] -= amt
    return _ok({"claim_id": c["claim_id"], "status": "cancelled", "released_budget": amt,
                "budget_available": st["budget"]["available"], "reason": args.get("reason", "")},
               "费控报销·财务共享平台组", 210)

HERO = {
    "fin.expense.claim.validate": _claim_validate,
    "fin.expense.claim.detail": _claim_detail,
    "fin.expense.claim.update": _claim_update,
    "fin.expense.claim.submit": _claim_submit,
    "fin.expense.claim.archive": _claim_archive,
    "fin.expense.claim.cancel": _claim_cancel,
    "common.project_master.detail": _project_detail,
    "common.project_master.update": _project_update,
    "common.project_master.query": _project_query,
    "budget.execution.detail": _budget_detail,
    "common.approval.create": _approval_create,
    "common.approval.query": _approval_query,
    "common.approval.urge": _approval_urge,
    "common.notify.create": _notify_create,
}

# ------------------------------------------------------------------ 通用模拟
def _generic(tool, args):
    """非关键接口按契约返回结构合理的模拟数据，让 1000 个接口都能被真正调用。"""
    seed = int(hashlib_seed(tool["id"] + json.dumps(args, ensure_ascii=False, sort_keys=True)))
    rnd = random.Random(seed)
    act, risk = tool["action"], tool["risk"]
    if act in ("detail",):
        data = {"id": args.get(tool["params"]["required"][0], f"{tool['object_key'].upper()}-0001"),
                "name": f"{tool['object']}示例记录", "status": rnd.choice(["active", "approved", "draft"]),
                "updated_at": "2026-12-06", "source": tool["owner"]}
    elif act in ("query", "export"):
        data = {"items": [{"id": f"{tool['object_key'].upper()}-{i:04d}", "status": "active"} for i in range(1, 4)],
                "total": 3}
    elif act == "validate":
        data = {"pass": True, "issues": [], "checked_rules": rnd.randint(3, 8)}
    elif act == "calc":
        data = {"result": round(rnd.uniform(100, 5000), 2), "currency": "CNY", "basis": "按制度规则与期间参数试算"}
    elif act in ("create", "submit"):
        data = {"id": f"{tool['object_key'].upper()}-{rnd.randint(1000,9999)}", "status": "created" if act == "create" else "submitted"}
    elif act == "approve":
        data = {"approval_id": f"APR-{rnd.randint(1000,9999)}", "status": "pending", "needs_human": True}
    elif act in ("update", "sync", "cancel", "archive", "close", "urge", "notify"):
        data = {"status": "done", "affected": 1, "note": f"{tool['action_cn']}执行成功"}
    elif act == "reconcile":
        data = {"diff_count": 0, "diff_items": [], "conclusion": "一致"}
    else:
        data = {"status": "ok"}
    return {"ok": True, "data": data, "source": f"{tool['domain_cn']}·{tool['owner']}",
            "trace": _STATE["trace_id"]}, min(600, max(60, int(tool["sla_ms"])))

def hashlib_seed(s):
    import hashlib
    return int(hashlib.md5(s.encode("utf-8")).hexdigest()[:12], 16)

def execute(tool, args):
    """执行一个接口调用，返回 (result, latency_ms, http_status)"""
    t0 = time.time()
    with _LOCK:
        fn = HERO.get(tool["id"])
        if fn:
            res, ms = fn(args or {})
            http = res.get("http_status", 200)
        else:
            res, ms = _generic(tool, args or {})
            http = 200
        _log(tool["id"], args or {}, res)
    # 模拟网络耗时（压缩到 20% 避免演示等待过久）
    ms = ms or tool.get("sla_ms") or 300
    time.sleep(min(0.35, ms / 1000 * 0.18))
    real_ms = int((time.time() - t0) * 1000)
    if res.get("ok") is False:
        http = res.get("http_status", 503)
    return res, real_ms, http

if __name__ == "__main__":
    print(json.dumps(snapshot(), ensure_ascii=False, indent=1))
    catalog = json.load(open(os.path.join(BASE, "catalog.json"), encoding="utf-8"))
    by_id = {t["id"]: t for t in catalog}
    for tid in ["fin.expense.claim.validate", "common.project_master.detail", "common.project_master.update",
                "common.approval.create", "common.approval.query"]:
        t = by_id[tid]
        r, ms, h = execute(t, {"claim_id": "CLM-2026-1208"} if "claim" in tid else
                           ({"project_id": "P-8821"} if "project" in tid else {"business_id": "CLM-2026-1208"}))
        print(tid, h, json.dumps(r, ensure_ascii=False)[:180])
