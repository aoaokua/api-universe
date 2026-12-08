# -*- coding: utf-8 -*-
"""可复跑冒烟测试：全链路 + 三种异常场景。改任何东西都先跑它。"""
import json, os, sys
import runtime

BASE = os.path.dirname(os.path.abspath(__file__))
CATALOG = {t["id"]: t for t in json.load(open(os.path.join(BASE, "catalog.json"), encoding="utf-8"))}

def call(tid, args):
    return runtime.execute(CATALOG[tid], args)

def data(r):
    return r[0]["data"] if r[0].get("ok") else {"__error": r[0]["error"], "__http": r[2]}

def ok(r):
    return r[0].get("ok", False)

fails = []
def check(cond, label):
    print(("  PASS  " if cond else "  FAIL  ") + label)
    if not cond:
        fails.append(label)

print("[1] 正常链路（自动通过）：就绪度 → 补数 → 审批 → 提交 → 归档")
runtime.reset("auto_approve")
d = data(call("fin.expense.claim.validate", {"claim_id": "CLM-2026-1208"}))
check(not d["ready"] and len(d["gaps"]) >= 2, "初始应不 ready，且至少有缺字段+审批两个缺口")
check(not ok(call("fin.expense.claim.submit", {"claim_id": "CLM-2026-1208", "reason": "尝试提交"})), "缺口未补时提交必须被拒")

d = data(call("common.project_master.detail", {"project_id": "P-8821"}))
check(d["cost_center"] == "CC-3302" and d["authority"] is True, "ERP-B 返回权威成本中心 CC-3302")

d = data(call("common.project_master.update", {"project_id": "P-8821", "cost_center": "CC-3302",
                                               "budget_subject": "6602", "reason": "跨系统回填"}))
check(d["status"] == "updated", "回填成功")
check(runtime.snapshot()["claim"]["cost_center"] == "CC-3302", "报销单已带上成本中心")

d = data(call("common.approval.create", {"business_id": "CLM-2026-1208", "business_type": "项目成本归属变更"}))
aid = d["approval_id"]
check(d["status"] == "pending", "审批已发起且待处理")
d = data(call("common.approval.query", {"approval_id": aid}))
check(d["status"] == "approved" and d["needs_human"] is False, "自动通过场景：查一次（D+1）即通过，不再需要人")
d = data(call("common.approval.urge", {"approval_id": aid, "level": 1}))
check(d["urged"] is True, "催办成功")
d = data(call("common.approval.query", {"approval_id": aid}))
check(d["status"] == "approved", "催办后审批通过")

d = data(call("fin.expense.claim.validate", {"claim_id": "CLM-2026-1208"}))
check(d["ready"] is True, "缺口补齐后 ready")

d = data(call("fin.expense.claim.submit", {"claim_id": "CLM-2026-1208", "reason": "前置条件已满足"}))
check(d["status"] == "submitted", "提交成功")
d = data(call("fin.expense.claim.archive", {"claim_id": "CLM-2026-1208", "reason": "流程结束归档"}))
check(d["status"] == "archived", "归档成功")

print("[2] 场景 timeout：ERP-B 首次 503，第二次恢复（验证重试）")
runtime.reset("timeout")
check(not ok(call("common.project_master.detail", {"project_id": "P-8821"})), "第 1 次应超时")
check(ok(call("common.project_master.detail", {"project_id": "P-8821"})), "第 2 次应恢复")
check(ok(call("common.project_master.detail", {"project_id": "P-8821"})), "第 2 次应恢复")

print("[3] 场景 reject：审批驳回后不可提交（验证补偿前置条件）")
runtime.reset("reject")
call("common.project_master.update", {"project_id": "P-8821", "cost_center": "CC-3302", "budget_subject": "6602"})
aid = data(call("common.approval.create", {"business_id": "CLM-2026-1208"}))["approval_id"]
call("common.approval.query", {"approval_id": aid})
d = data(call("common.approval.query", {"approval_id": aid}))
check(d["status"] == "rejected", "审批应为 rejected")
check(not ok(call("fin.expense.claim.submit", {"claim_id": "CLM-2026-1208"})), "驳回后提交必须被拒")

print("[4] 场景 short_budget：预算不足应体现在缺口里")
runtime.reset("short_budget") if False else None
runtime.reset("normal")
runtime._STATE["budget"]["available"] = 1200
d = data(call("fin.expense.claim.validate", {"claim_id": "CLM-2026-1208"}))
check(any(g["type"] == "budget_short" for g in d["gaps"]), "预算缺口应被识别")
check(not ok(call("fin.expense.claim.submit", {"claim_id": "CLM-2026-1208"})), "预算不足时提交必须被拒")

print("[5] 人工审批信号（normal 场景必须人点，Agent 不能自批）")
runtime.reset("normal")
call("common.project_master.update", {"project_id": "P-8821", "cost_center": "CC-3302", "budget_subject": "6602"})
aid = data(call("common.approval.create", {"business_id": "CLM-2026-1208"}))["approval_id"]
for _ in range(4):
    d = data(call("common.approval.query", {"approval_id": aid}))
check(d["status"] == "pending", "没人点同意时必须一直 pending")
runtime.set_approval("approved")
check(runtime.snapshot()["approval"]["status"] == "approved", "人工点同意后状态变为 approved")
check(ok(call("fin.expense.claim.submit", {"claim_id": "CLM-2026-1208"})), "人工通过后可提交")

print("[6] 目录完整性")
check(len(CATALOG) == 1000, "接口数量应为 1000")
check(sum(1 for t in CATALOG.values() if t["needs_human"]) == 67, "需人工确认的审批类接口应为 67")
check(all(t["desc"] and t["params"]["required"] for t in CATALOG.values()), "每个接口都有描述与必填主键")

print()
if fails:
    print(f"FAILED: {len(fails)} 项")
    for f in fails: print(" -", f)
    sys.exit(1)
print("ALL PASS")
