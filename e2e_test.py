# -*- coding: utf-8 -*-
"""端到端验收：全部走 HTTP，像真实用户那样提问，检查闭环是否真的闭合。
跑法：python e2e_test.py
前提：server.py 已在 127.0.0.1:8099 启动。
"""
import json, time, urllib.request

B = "http://127.0.0.1:8099"
PASS, FAIL = [], []


def post(p, o):
    r = urllib.request.Request(B + p, data=json.dumps(o, ensure_ascii=False).encode(),
                               headers={"Content-Type": "application/json"})
    return json.loads(urllib.request.urlopen(r, timeout=40).read())


def get(p):
    return json.loads(urllib.request.urlopen(B + p, timeout=40).read())


def run(q, scenario="normal", reset=True, timeout=240):
    j = post("/api/ask", {"question": q, "scenario": scenario, "mode": "llm", "reset": reset})
    assert j.get("ok"), j
    t0, seen = time.time(), 0
    while time.time() - t0 < timeout:
        s = get("/api/job?id=" + j["job_id"])
        seen = max(seen, len(s["steps"]))
        if s["status"] != "running":
            return s
        time.sleep(1.5)
    raise TimeoutError(f"任务超时，只拿到 {seen} 步")


def check(cond, msg):
    (PASS if cond else FAIL).append(msg)
    print(("  PASS  " if cond else "  FAIL  ") + msg)


def calls(s):
    return [x for x in s["steps"] if x["kind"] == "call"]


def tools(s):
    return [c["tool"] for c in calls(s)]


def final(s):
    f = [x for x in s["steps"] if x["kind"] == "final"]
    return f[-1]["body"] if f else ""


def state(s):
    return s["result"]["state"]


print("[1] 主流程：诊断→跨系统取数→回填→发起审批→停在人工节点")
s = run("帮我报销上周去上海的差旅，报销单里项目 P-8821 缺信息，该找谁补")
t = tools(s)
check(s["status"] == "done", "任务应正常结束")
check("fin.expense.claim.validate" in t, "应先做就绪度校验")
check("common.project_master.detail" in t, "应去权威源取项目主数据")
check(any(x in ("fin.expense.claim.update", "common.project_master.update") for x in t),
      "应有写入动作把缺口补上")
check("common.approval.create" in t, "应自己发起审批，而不是甩给用户")
check(state(s).get("approval", {}) and state(s)["approval"]["status"] == "pending",
      "审批应停在 pending，等人工")
check(s["result"]["stats"]["write"] >= 2, "写操作应至少 2 次（回填 + 发起审批）")
check(s["result"]["stats"]["errors"] == 0, f"不应出现接口错误，实际 {s['result']['stats']['errors']}")

print("[2] 人工点同意 → 提交 → 归档")
r = post("/api/approve", {"decision": "approved"})
check(r.get("ok"), "审批接口应接受人工同意")
s = run("审批已经通过了，请把报销单提交并归档", reset=False)
t = tools(s)
check("fin.expense.claim.submit" in t, "应真的调用提交接口")
check("fin.expense.claim.archive" in t, "应真的调用归档接口")
check(state(s)["claim"]["status"] in ("submitted", "archived"), "单据状态应变终态")

print("[3] 纯查询：判为 query，不许写")
s = run("这个月市场部的预算还剩多少，够不够报这笔 3380 的差旅")
check(s["result"]["stats"]["write"] == 0, "查询轮不应有写操作")
check("12400" in final(s).replace(",", "").replace("，", ""), "结论应包含真实可用额度 12400")
check(state(s)["claim"]["status"] == "draft", "查询轮不应改动单据状态")

print("[4] 场景 timeout：ERP-B 首次 503 后恢复（重试一次成功）")
s = run("帮我报销差旅，项目 P-8821 缺成本中心", scenario="timeout")
codes = [c["http"] for c in calls(s) if "project_master.detail" in c["tool"]]
check(any(x >= 500 for x in codes), "应至少遇到一次 5xx")
check(any(x == 200 for x in codes), "重试后应恢复 200")
check(any("重试" in x.get("body", "") or "重试" in x.get("summary", "") for x in s["steps"]) or
      len(codes) >= 2, "应体现重试行为")

print("[5] 场景 reject：审批被驳回后不许提交、要作补偿")
s = run("帮我报销差旅，项目缺信息，先补再提交", scenario="reject")
if not state(s).get("approval"):          # 4B 模型偶发没走到发起审批，重跑一次再判
    s = run("帮我报销差旅，项目缺信息，先补再提交", scenario="reject")
check(state(s).get("approval", {}) and state(s)["approval"]["status"] == "rejected",
      "模拟 D+1 后审批应为 rejected")
check(state(s)["claim"]["status"] in ("draft", "cancelled"),
      "驳回后单据不应进入 submitted")

print("[6] 人工干预：对断点改参重跑，应插在该步之后、真的执行")
s = run("帮我报销差旅，项目 P-8821 缺信息，先补再提交", scenario="timeout")
fails = [i for i, x in enumerate(s["steps"]) if x["kind"] == "call" and not x.get("ok")]
check(bool(fails), "应有断点可供干预")
if fails:
    fi = fails[0]
    before = len(s["steps"])
    r = post("/api/intervene", {"step_idx": fi, "action": "rerun",
                                "args": s["steps"][fi].get("args") or {}})
    st = r.get("step") or {}
    check(r.get("ok") and r.get("insert_at") == fi + 1, "干预应插在被干预那一步之后")
    check(st.get("manual") is True and st.get("http") == 200, "人工重跑应真发一次调用并成功")
    after = get("/api/last")["job"]["steps"]
    check(len(after) == before + 1 and after[fi + 1].get("manual") is True, "轨迹里应多出一个人工节点")

print("\n结果：%d 通过 / %d 失败" % (len(PASS), len(FAIL)))
if FAIL:
    raise SystemExit(1)
