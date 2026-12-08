# -*- coding: utf-8 -*-
"""
编排 Agent：意图路由 → 语义检索 → 逐步决策 → 真实调用 → 观察 → 收敛。
默认走本地 Ollama；模型不可用时可用 replay 模式（预置路径，界面上会标明）。
"""
import json, os, re, time, urllib.request
import runtime, retrieval

BASE = os.path.dirname(os.path.abspath(__file__))
OLLAMA = os.environ.get("DEMO_OLLAMA", "http://127.0.0.1:11435")
MODEL = os.environ.get("DEMO_MODEL", "SparkLLM/Spark-X2.6-4B:q4_k_m")
MAX_STEPS = 14

DOMAIN_LIST = ["费控报销", "总账核算", "预算成本", "采购供应", "合同用印", "人力组织",
               "薪酬发放", "项目交付", "资产设备", "客户销售", "IT 运维", "税务发票", "主数据与协同"]

# 平台级原语：审批、通知、主数据权威源查询——任何业务场景都要用，不靠检索，常驻工具列表
PLATFORM_TOOLS = ["common.approval.create", "common.approval.query", "common.approval.urge",
                  "common.notify.create", "common.project_master.detail"]

CATALOG = json.load(open(os.path.join(BASE, "catalog.json"), encoding="utf-8"))
BY_ID = {t["id"]: t for t in CATALOG}
RETRIEVER = retrieval.Retriever(CATALOG)


# ------------------------------------------------------------------ 模型调用
def chat(messages, num_predict=320, temperature=0.0, timeout=120):
    """Spark-X2.6 是思考型模型：不开 think 时正文干净、速度快；开了会把结果写进 thinking 字段。"""
    body = json.dumps({
        "model": MODEL, "messages": messages, "stream": False, "keep_alive": "60m",
        "think": False,
        "options": {"temperature": temperature, "top_p": 0.9, "num_predict": num_predict, "num_ctx": 4096},
    }, ensure_ascii=False).encode()
    req = urllib.request.Request(f"{OLLAMA}/api/chat", data=body,
                                 headers={"Content-Type": "application/json"})
    t0 = time.time()
    with urllib.request.urlopen(req, timeout=timeout) as r:
        d = json.loads(r.read())
    msg = d["message"]
    content = msg.get("content") or ""
    if not content.strip() and msg.get("thinking"):
        content = msg["thinking"]
    return content, {
        "ms": int((time.time() - t0) * 1000),
        "prompt_tokens": d.get("prompt_eval_count", 0),
        "out_tokens": d.get("eval_count", 0),
        "load_s": round(d.get("load_duration", 0) / 1e9, 1),
    }


def _extract_json(text):
    text = re.sub(r"```(?:json)?", "", text).strip()
    s, e = text.find("{"), text.rfind("}")
    if s >= 0 and e > s:
        try:
            return json.loads(text[s:e+1])
        except Exception:
            pass
    m = re.search(r'"tool"\s*:\s*"([^"]+)"', text)
    if m:
        args = {}
        ma = re.search(r'"args"\s*:\s*(\{.*\})', text, re.S)
        if ma:
            try:
                args = json.loads(ma.group(1))
            except Exception:
                args = {}
        th = re.search(r'"thought"\s*:\s*"([^"]*)"', text)
        return {"tool": m.group(1), "args": args, "thought": th.group(1) if th else ""}
    return None


# ------------------------------------------------------------------ 路由
ROUTER_SYS = """你是企业业务路由器。任务：看清用户要办成什么事，选出最相关的业务域，并把需求改写成一句"能力需求"。
可选业务域：""" + "、".join(DOMAIN_LIST) + """
规则：
1. 业务域选 1-3 个，按相关度排序。
2. intent 判断：只是问情况、问还剩多少、问能不能报 → query；要真的办掉（提交/发起/补上/归档）→ execute。
3. task 必须以动词开头（校验/查询/创建/发起/回填/提交），只写"要做什么能力"，禁止出现"帮我""怎么样""这个"等口语，禁止照抄原句，40 字内。
4. 只输出一个 JSON，不要解释、不要 markdown。
格式：{"domains":["业务域"],"intent":"query|execute","task":"能力需求","reason":"为什么"}

示例：
用户：帮我订下周三去上海的机票，回来报销
输出：{"domains":["费控报销","采购供应"],"intent":"execute","task":"创建出差申请与机票预订，生成可报销的行程单据","reason":"要真的把行程订下来"}
用户：这个月市场部预算还剩多少
输出：{"domains":["预算成本"],"intent":"query","task":"查询市场部本月预算余额与执行情况","reason":"只是问数"}
"""

def route(question):
    txt, meta = chat([{"role": "system", "content": ROUTER_SYS},
                      {"role": "user", "content": question}], num_predict=160)
    obj = _extract_json(txt) or {}
    doms = [d for d in obj.get("domains", []) if d in DOMAIN_LIST]
    if not doms:
        for d in DOMAIN_LIST:
            if d in txt:
                doms.append(d)
    if not doms:
        doms = DOMAIN_LIST[:3]
    task = (obj.get("task") or "").strip() or question
    intent = obj.get("intent") if obj.get("intent") in ("query", "execute") else "execute"
    return {"domains": doms[:3], "task": task[:60], "intent": intent,
            "reason": obj.get("reason", ""), "meta": meta, "raw": txt}


# ------------------------------------------------------------------ 短名单
def shortlist(task, question, domains, k=16):
    doms = list(domains)
    if "主数据与协同" not in doms:
        doms.append("主数据与协同")
    base = RETRIEVER.topk(f"{task} {question}", k=90, domains=doms, per_obj=3)
    quota = {}
    for i, d in enumerate(doms):
        quota[d] = [8, 5, 3][i] if i < 3 else 3
    if "主数据与协同" in doms:
        quota["主数据与协同"] = max(quota.get("主数据与协同", 0), 4)
    out, cnt = [], {}
    for t in base:
        d = t["domain_cn"]
        if cnt.get(d, 0) < quota.get(d, 6):
            cnt[d] = cnt.get(d, 0) + 1
            out.append(t)
        if len(out) >= k:
            break
    if len(out) < k:
        for t in base:
            if t not in out:
                out.append(t)
            if len(out) >= k:
                break
    return out


# ------------------------------------------------------------------ 规划
PLANNER_SYS = """你是企业业务编排 Agent。你只能通过工具完成工作，绝不编造数据。
输出规则：每次只输出一个 JSON 对象，不要解释、不要 markdown、不要多余文字。
格式：{"thought":"一句话说明为什么走这一步","tool":"工具ID","args":{...}}
结束：{"thought":"条件已满足或已阻塞","tool":"finish","args":{"answer":"给用户的结论","done":true}}
（done=true 表示目标已达成；确实被卡住（审批被驳回、预算不足）时用 done=false 并在 answer 里写清卡在哪）

硬性规则：
1. 先诊断（校验/查询）再写入；写操作的 args 必须带 reason。
2. 审批类动作绝不能自己批准，只能发起、查询、催办；pending 时如实告知"等待人工"。
3. 工具返回 ok=false 时，读错误信息决定重试或换路，不要原样重复。规则：**http ≥ 500 或错误信息含"超时/建议重试"的只读调用，必须原样重试，最多 3 次**；4xx 业务拒绝不要重试，换路。
4. 同一工具同样的参数不要调第二次；结果一样就必须换路。
5. 只有两种情况可以 finish：目标动作已 ok=true 成功；或确认被阻塞（如审批未通过）并已发出通知。
5b. 提交成功后，若工具箱里有归档接口，继续归档，把闭环走完。
5c. 审批状态为 rejected 时：作废单据释放预算占用，并通知申请人，不要重试提交。
6. 严禁把该自己做的动作甩给用户（如"请你发起审批""请你补填"）；列表里有这个能力且前置条件满足，就必须自己调。
7. 如果需要的动作不在下面列表里，先调 catalog.search 按关键词搜目录，再用搜到的接口。
8. 最多 10 步；只能使用真实的工具 ID，不要发明新工具。

可用工具（本轮从 1000 个接口中召回）：
- catalog.search｜接口目录检索｜参数:query｜在 1000 个企业接口里按关键词找能力（如"提交报销""预算余额""催办审批"）
"""

# 技能层：这类任务的标准作业顺序（SOP）。模型可以偏离，但偏离要有理由，编排层仍会校验收尾。
SOP = {
    "claim": "标准作业（报销推进）：① fin.expense.claim.validate 看缺口 → ② common.project_master.detail 取权威值（遇 5xx 原样重试）→ ③ 用 fin.expense.claim.update 回填 cost_center 与 budget_subject → ④ claim.validate 复核 ready=true → ⑤ common.approval.create 发起审批 → ⑥ common.approval.query 确认 pending 后 finish。审批被驳回则作废单据释放预算并通知申请人。",
    "budget_query": "标准作业（查预算）：直接调 budget.execution.detail，把 available 的具体金额写进 answer 后立刻 finish，不要做别的动作。",
}


def tool_line(t):
    req = ",".join(t["params"].get("required", []))
    opt = [k for k in t["params"]["properties"] if k not in t["params"].get("required", [])]
    params = req + (("; 可选:" + ",".join(opt)) if opt else "")
    flag = " [需人工]" if t["needs_human"] else (" [写]" if t["risk"] == "write" else "")
    return f"- {t['id']}｜{t['title']}{flag}｜参数:{params}｜{t['desc'][:96]}"


def _find_tool(raw, tools):
    raw = (raw or "").strip()
    if raw in {t["id"] for t in tools}:
        return raw
    low = raw.lower()
    for t in tools:
        if t["id"].lower() == low:
            return t["id"]
    for t in tools:
        if raw and (raw in t["id"] or t["id"] in raw or raw in t["title"]):
            return t["id"]
    return None


def _state_hint():
    """把平台侧的当前业务状态压缩成 4 行喂给模型，避免它在同一堆查询里打转。"""
    s = runtime.snapshot()
    c, p, b, a = s["claim"], s["project"], s["budget"], s["approval"]
    lines = [
        f"报销单 {c['claim_id']}｜金额 {c['amount']}｜成本中心 {c.get('cost_center') or '空'}"
        f"｜预算科目 {c.get('budget_subject') or '空'}｜状态 {c['status']}",
        "缺失字段：" + ("、".join(k for k in ("cost_center", "budget_subject") if not c.get(k)) or "无"),
        f"项目主数据 {p['project_id']}｜成本中心 {p.get('cost_center') or '空'}"
        f"｜预算科目 {p.get('budget_subject') or '空'}",
        f"预算 {b['budget_id']}｜可用 {b['available']} 元｜本次需 {c['amount']} 元",
        (f"审批 {a['approval_id']}｜{a['status']}｜已等待 {a['hours_waiting']} 小时" if a else "审批 尚未发起"),
        "范围限制：只处理已存在的报销单 CLM-2026-1208，禁止新建单据；只有审批被驳回时才作废",
    ]
    return "当前业务状态：\n" + "\n".join("- " + x for x in lines)


def _summary(res, limit=420):
    s = json.dumps(res, ensure_ascii=False)
    return s if len(s) <= limit else s[:limit] + "…(截断)"


# ------------------------------------------------------------------ 主循环
def run(question, scenario="normal", mode="llm", reset=True, on_step=None):
    t_start = time.time()
    if reset:
        runtime.reset(scenario)
    steps, stats = [], {"calls": 0, "read": 0, "write": 0, "approve": 0,
                        "prompt_tokens": 0, "out_tokens": 0, "errors": 0}

    def emit(step):
        """写一条轨迹，同时推给界面（边跑边出，不是跑完再放动画）"""
        steps.append(step)
        if on_step:
            try:
                on_step(step)
            except Exception:
                pass

    n = 0
    if not RETRIEVER.ready:
        RETRIEVER.build_index()

    if mode == "replay":
        return _run_replay(question, scenario, t_start, on_step)

    # 1 路由
    try:
        r = route(question)
    except Exception as e:
        r = {"domains": ["费控报销", "主数据与协同", "预算成本"], "task": question,
             "reason": f"模型不可用，退回全域检索（{type(e).__name__}）", "meta": {}}
    emit({"i": 0, "kind": "route", "title": "意图路由",
                  "body": f"{'查询' if r.get('intent') == 'query' else '办理'}｜业务域：{' / '.join(r['domains'])}",
                  "detail": r["task"], "note": r["reason"],
                  "meta": {"model": MODEL, "ms": r["meta"].get("ms", 0)}})
    stats["prompt_tokens"] += r["meta"].get("prompt_tokens", 0)
    stats["out_tokens"] += r["meta"].get("out_tokens", 0)

    # 2 检索
    tools = shortlist(r["task"], question, r["domains"])
    have = {t["id"] for t in tools}
    tools = [BY_ID[i] for i in PLATFORM_TOOLS if i in BY_ID and i not in have] + tools
    intent = r.get("intent", "execute")
    if intent == "query":
        # 只问不办：写接口直接从工具箱里摘掉，从源头杜绝"顺手把事办了"
        tools = [t for t in tools if t["risk"] == "read"]
    emit({"i": 0, "kind": "retrieve", "title": "语义检索",
                  "body": f"从 1000 个接口中召回 {len(tools)} 个候选",
                  "items": [{"id": t["id"], "title": t["title"], "domain": t["domain_cn"],
                             "score": t.get("_score", 0), "lex": t.get("_lex", 0), "sem": t.get("_sem", 0),
                             "risk": t["risk"], "human": t["needs_human"]} for t in tools]})

    # 3 决策循环
    history, seen, transient = [], {}, {}
    finish_guard_used = False
    sys_prompt = PLANNER_SYS + "\n".join(tool_line(t) for t in tools)
    if "费控报销" in r["domains"]:
        sys_prompt += "\n\n" + SOP["claim"]
    if intent == "query" and "预算成本" in r["domains"]:
        sys_prompt += "\n\n" + SOP["budget_query"]
    if intent == "query":
        sys_prompt += ("\n本轮是查询类任务：只准调只读接口回答用户问的那件事，"
                       "不要做就绪度体检、不要串联办理流程、不要顺手补数据；拿到数字就用 finish 回答，3 步内结束。")
    for step in range(1, MAX_STEPS + 1):
        n += 1
        msgs = [{"role": "system", "content": sys_prompt},
                {"role": "user", "content": f"用户问题：{question}\n\n{_state_hint()}\n\n本轮还剩 {MAX_STEPS - step + 1} 步。"}]
        if history:
            msgs.append({"role": "user", "content": "已执行的步骤：\n" + "\n".join(history[-7:])})
        try:
            txt, meta = chat(msgs)
        except Exception as e:
            emit({"i": n, "kind": "error", "title": "模型调用失败",
                          "body": f"{type(e).__name__}: {e}"})
            break
        stats["prompt_tokens"] += meta.get("prompt_tokens", 0)
        stats["out_tokens"] += meta.get("out_tokens", 0)

        act = _extract_json(txt)
        if not act:
            txt2, meta2 = chat(msgs + [{"role": "user", "content": "只输出一个 JSON 对象，不要任何解释。"}],
                               num_predict=200)
            stats["prompt_tokens"] += meta2.get("prompt_tokens", 0)
            stats["out_tokens"] += meta2.get("out_tokens", 0)
            act = _extract_json(txt2)
            if not act:
                emit({"i": n, "kind": "error", "title": "输出无法解析", "body": txt[:300]})
                break

        thought = (act.get("thought") or "").strip()
        raw_tool = act.get("tool") or ""
        args = act.get("args") or {}

        if raw_tool == "finish":
            a_args = act.get("args") if isinstance(act.get("args"), dict) else {}
            ans = a_args.get("answer") or thought
            snap0 = runtime.snapshot()
            if intent == "query":
                terminal = stats["read"] > 0
            else:
                ap = snap0.get("approval")
                queried = any(x.get("kind") == "call" and x.get("tool") == "common.approval.query"
                              and x.get("ok") for x in steps)
                terminal = snap0["claim"]["status"] in ("submitted", "archived", "cancelled") or (
                    bool(ap) and ap["status"] == "pending" and snap0["messages"] > 0 and queried)
            claimed_done = bool(a_args.get("done", True))
            if claimed_done and not terminal and not finish_guard_used:
                finish_guard_used = True
                emit({"i": n, "kind": "think", "title": "收尾被驳回",
                              "body": "状态机检查未通过：单据还没提交/归档，或审批状态没核实/没通知",
                              "detail": ans[:180]})
                history.append(
                    f"第{step}步：你想 finish，但状态机显示报销单仍为 {snap0['claim']['status']}、"
                    f"审批{'已发起' if snap0.get('approval') else '未发起'}。"
                    "必须继续调用工具：要么把单据提交成功，要么先 query 一次审批状态、确认 pending 并发出通知。")
                continue
            emit({"i": n, "kind": "final", "title": "结论", "body": ans, "thought": thought,
                          "meta": {"ms": meta["ms"], "done": claimed_done, "terminal": terminal}})
            break

        # 元工具：按关键词在 1000 个接口里捞能力（渐进披露）
        if raw_tool == "catalog.search":
            q = str(args.get("query") or args.get("q") or question)[:60]
            hits = RETRIEVER.topk(q, k=8, per_obj=3, obj_boost=True)
            res = {"ok": True, "data": {"query": q, "total": len(CATALOG), "hits": [
                {"id": h["id"], "title": h["title"], "domain": h["domain_cn"], "score": h["_score"]}
                for h in hits]}, "source": "接口目录"}
            stats["calls"] += 1
            stats["read"] += 1
            emit({"i": n, "kind": "think", "title": "检索目录 · catalog.search",
                          "body": thought, "detail": f"关键词：{q}"})
            emit({"i": n, "kind": "call", "title": "接口目录检索", "body": "在 1000 个接口里按关键词找能力",
                          "tool": "catalog.search", "method": "GET", "path": "/catalog/search",
                          "args": {"query": q}, "http": 200, "ms": 0, "risk": "read", "human": False,
                          "result": res, "ok": True, "summary": _summary(res, 260)})
            for h in hits:
                if h["id"] not in {t["id"] for t in tools}:
                    tools.append(h)
                    sys_prompt += "\n" + tool_line(h)
            history.append(f"第{step}步：catalog.search({q}) → {[h['id'] for h in hits]}")
            continue

        tid = _find_tool(raw_tool, tools)
        direct = False
        if not tid and raw_tool in BY_ID:
            tid, direct = raw_tool, True
        if not tid:
            emit({"i": n, "kind": "think", "title": "工具越界", "body": thought,
                          "detail": f"模型选择了不存在的接口：{raw_tool}，已拒绝"})
            history.append(f"第{step}步：选择了不存在的工具 {raw_tool}，被拒绝。请用列表里的 ID 或先 catalog.search。")
            stats["errors"] += 1
            continue

        tool = BY_ID[tid]
        if direct:
            emit({"i": n, "kind": "think", "title": "目录直调", "body": thought,
                          "detail": f"{tid} 不在召回名单，但存在于接口目录，按契约直调"})
            tools.append(tool)
            sys_prompt += "\n" + tool_line(tool)
        if isinstance(args, str):
            args = {"note": args}
        # 统一参数名：接受对象中文名等常见变体
        clean = {}
        for k, v in args.items():
            if k in tool["params"]["properties"]:
                clean[k] = v
        for req in tool["params"].get("required", []):
            if req not in clean:
                for k, v in args.items():
                    if k in ("id", "no", "code") and isinstance(v, str):
                        clean[req] = v
        emit({"i": n, "kind": "think", "title": f"决策 · {tool['title']}",
                      "body": thought, "detail": f"{tool['id']}", "meta": {"ms": meta["ms"]}})
        if tool["risk"] != "read":
            stats["write"] += 1
        else:
            stats["read"] += 1
        if tool["needs_human"]:
            stats["approve"] += 1

        key = f"{tid}|{json.dumps(clean, sort_keys=True, ensure_ascii=False)}"
        seen[key] = seen.get(key, 0) + 1
        limit = 4 if tid == "common.approval.query" else 2
        # 5xx 属于瞬时故障，允许重试到 limit+2；4xx 业务拒绝立刻拦
        block = seen[key] > limit and not (transient.get(key) and seen[key] <= limit + 2)
        if block:
            res = {"ok": False, "source": "编排层", "error": {
                "code": "REPEAT_CALL",
                "message": f"{tid} 用相同参数已执行 {seen[key] - 1} 次，结果不会变；必须换路、换参或 finish 说明阻塞"}}
            ms, http = 0, 409
        else:
            res, ms, http = runtime.execute(tool, clean)
            transient[key] = http >= 500
        stats["calls"] += 1
        emit({"i": n, "kind": "call", "title": tool["title"],
                      "body": tool["desc"], "tool": tool["id"], "method": tool["method"],
                      "path": tool["path"], "args": clean, "http": http, "ms": ms,
                      "risk": tool["risk"], "human": tool["needs_human"],
                      "result": res, "ok": bool(res.get("ok")),
                      "summary": _summary(res, 260)})
        history.append(f"第{step}步：调用 {tid}({json.dumps(clean, ensure_ascii=False)}) → {_summary(res, 200)}")

        if not res.get("ok"):
            stats["errors"] += 1
            if http >= 500 and tool["risk"] == "read":
                history.append(f"注意：{tid} 返回 {http}，属于瞬时故障，必须用相同参数重试（最多 3 次），不要换工具。")
        if seen[key] >= limit:
            history.append(f"警告：{tid} 用相同参数已调用 {seen[key]} 次，结果不会变，必须换路或 finish 说明阻塞。")

    if not any(x["kind"] == "final" for x in steps):
        emit({"i": n + 1, "kind": "final", "title": "步数用尽",
              "body": f"没有在 {MAX_STEPS} 步内收敛。已完成的调用见上方轨迹，未完成的动作不假装成功。"})

    # 终态：是否停在人工节点
    snap = runtime.snapshot()
    if snap.get("approval") and snap["approval"]["status"] == "pending":
        emit({"i": n + 1, "kind": "human", "title": "停在人工节点",
                      "body": "审批已发起，等待审批人处理；Agent 不会自己批准。",
                      "approval": snap["approval"]})

    return _pack(question, scenario, mode, steps, stats, t_start)


# ------------------------------------------------------------------ 本轮复盘（由系统自己讲）
_RETRO_SYS = """你是企业 API 编排内核，刚跑完一次真实任务。用四行中文复盘这次任务，每行必须以固定前缀开头：
做了什么：
碰到问题：
怎么解决：
还没办：
每行不超过 45 个字，只写事实，不要道歉、不要客套、不要解释你是什么。"""


def _retro_facts(steps, stats):
    calls = [s for s in steps if s.get("kind") == "call"]
    bad = [s for s in calls if not s.get("ok")]
    writes = [s for s in calls if s.get("risk") == "write" and s.get("ok")]
    humans = [s for s in steps if s.get("kind") == "human"]
    finals = [s for s in steps if s.get("kind") == "final"]
    domains = sorted({s.get("tool", "").split(".")[0] for s in calls if s.get("tool")})
    return {
        "calls": len(calls), "bad": len(bad), "writes": len(writes),
        "humans": len(humans), "finished": bool(finals),
        "bad_tools": [s.get("tool") for s in bad][:4],
        "wrote": [s.get("tool") for s in writes][:4],
        "approval": (runtime.snapshot().get("approval") or {}).get("status", ""),
        "claim": (runtime.snapshot().get("claim") or {}).get("status", ""),
        "domains": domains[:4], "steps": len(steps),
    }


def _retro_rule(f, steps):
    done = [f"跑了 {f['steps']} 步，真实调用接口 {f['calls']} 次（写 {f['writes']} 次）"]
    if f["domains"]:
        done.append("跨了 " + "、".join(f["domains"]) + " 这几个业务域")
    if f["approval"] or f["claim"]:
        done.append(f"单据 {f['claim'] or '-'} / 审批 {f['approval'] or '-'}")
    issues = []
    if f["bad"]:
        issues.append(f"{f['bad']} 次调用被拒或超时：{', '.join(x for x in f['bad_tools'] if x)}")
    if f["humans"]:
        issues.append("停在人工闸门，审批没有自动通过（我也不该自己批）")
    if not issues:
        issues.append("没有失败调用，主要风险是字段缺失导致后面必须回补")
    fixes = []
    if f["bad"]:
        fixes.append("失败那跳按换路/重试继续，没有硬推同一接口")
    if f["writes"]:
        fixes.append("用写接口回填权威源并留痕，再发起审批")
    if f["humans"]:
        fixes.append("把审批交回人，Agent 只催办、不代批")
    if not fixes:
        fixes.append("沿召回结果直接串起来，没绕路")
    todo = []
    if f["approval"] == "pending" or f["humans"]:
        todo.append("审批仍需审批人点同意，通过后还要提交与归档")
    if f["claim"] and f["claim"] != "submitted":
        todo.append(f"报销单仍是 {f['claim']} 状态，闭环还没走完")
    if f["bad"]:
        todo.append("失败接口对应的上游数据质量要人去看")
    if not todo:
        todo.append("这条链路已闭环，剩下的是把它接进真实网关与权限")
    return {"done": done, "issues": issues, "fixes": fixes, "todo": todo}


def build_retro(question, steps, stats, use_llm=True):
    """返回四段复盘：做了什么 / 碰到问题 / 怎么解决 / 还没办。模型失败自动退回事实模板。"""
    f = _retro_facts(steps, stats)
    base = _retro_rule(f, steps)
    out = {"source": "rule", "facts": f, "done": base["done"],
           "issues": base["issues"], "fixes": base["fixes"], "todo": base["todo"]}
    if not use_llm:
        return out
    trail = []
    for s in steps:
        k = s.get("kind")
        if k == "call":
            trail.append(f"调 {s.get('tool')} → HTTP {s.get('http')} {'成功' if s.get('ok') else '失败'}")
        elif k == "final":
            trail.append("收尾：" + (s.get("body") or "")[:70])
        elif k == "human":
            trail.append("停在人工节点")
        elif k == "manual":
            trail.append("人工干预：" + (s.get("body") or "")[:50])
    trail = "\n".join(trail[-14:])
    fact_line = (f"提问：{question}\n接口调用 {f['calls']} 次（失败 {f['bad']}），写操作 {f['writes']} 次，"
                 f"人工节点 {f['humans']} 个，单据状态 {f['claim'] or '-'}，审批状态 {f['approval'] or '-'}\n轨迹：\n{trail}")
    try:
        txt, _ = chat([{"role": "system", "content": _RETRO_SYS},
                       {"role": "user", "content": fact_line}], num_predict=260, timeout=90)
    except Exception:
        return out
    parsed = {}
    for line in (txt or "").splitlines():
        line = line.strip().lstrip("-*· ").strip()
        for key, tag in (("done", "做了什么"), ("issues", "碰到问题"), ("fixes", "怎么解决"), ("todo", "还没办")):
            if line.startswith(tag):
                val = line[len(tag):].lstrip("：: ").strip()
                if val and len(val) <= 90:
                    parsed[key] = val
    if len(parsed) == 4:
        for k in parsed:
            base_list = [parsed[k]] + [x for x in out[k] if x != parsed[k]][:2]
            out[k] = base_list
        out["source"] = "model"
    return out


def _pack(question, scenario, mode, steps, stats, t_start):
    stats["elapsed_ms"] = int((time.time() - t_start) * 1000)
    return {
        "question": question, "scenario": scenario, "mode": mode, "model": MODEL,
        "steps": steps, "stats": stats, "state": runtime.snapshot(),
        "retro": build_retro(question, steps, stats,
                    use_llm=(mode == "llm" and os.environ.get("DEMO_RETRO", "1") != "0")),
        "index": {"size": RETRIEVER.N, "ready": RETRIEVER.ready,
                  "embed_error": RETRIEVER.embed_error},
    }


# ------------------------------------------------------------------ 回放模式
def _run_replay(question, scenario, t_start, on_step=None):
    """不调模型，按预置路径执行——用于模型故障时的兜底演示，界面会显式标注。"""
    steps, stats = [], {"calls": 0, "read": 0, "write": 0, "approve": 0,
                        "prompt_tokens": 0, "out_tokens": 0, "errors": 0}

    def emit(step):
        steps.append(step)
        if on_step:
            try:
                on_step(step)
            except Exception:
                pass
    tools = shortlist("校验报销单是否具备提交条件并补全缺失字段，发起审批后提交",
                      question, ["费控报销", "主数据与协同", "预算成本"])
    emit({"i": 0, "kind": "route", "title": "意图路由（回放）",
                  "body": "业务域：费控报销 / 主数据与协同 / 预算成本",
                  "detail": "预置路径，未调用模型", "meta": {}})
    emit({"i": 0, "kind": "retrieve", "title": "语义检索",
                  "body": f"从 1000 个接口中召回 {len(tools)} 个候选",
                  "items": [{"id": t["id"], "title": t["title"], "domain": t["domain_cn"],
                             "score": t.get("_score", 0), "lex": t.get("_lex", 0), "sem": t.get("_sem", 0),
                             "risk": t["risk"], "human": t["needs_human"]} for t in tools]})
    plan = [
        ("fin.expense.claim.validate", {"claim_id": "CLM-2026-1208"}, "先做就绪度体检，看缺什么"),
        ("common.project_master.detail", {"project_id": "P-8821"}, "本地主数据缺成本中心，去权威源取"),
        ("common.project_master.update", {"project_id": "P-8821", "cost_center": "CC-3302",
                                          "budget_subject": "6602", "reason": "跨系统回填项目成本归属"}, "回填并留痕"),
        ("common.approval.create", {"business_id": "CLM-2026-1208", "business_type": "项目成本归属变更"}, "跨部门变更需要审批"),
        ("common.approval.query", {"approval_id": ""}, "查审批状态，不能自批"),
    ]
    n = 0
    for tid, args, why in plan:
        n += 1
        t = BY_ID[tid]
        if tid == "common.approval.query":
            snap = runtime.snapshot()
            args = {"approval_id": (snap.get("approval") or {}).get("approval_id", "")}
        emit({"i": n, "kind": "think", "title": f"决策 · {t['title']}", "body": why, "detail": tid})
        res, ms, http = runtime.execute(t, args)
        stats["calls"] = stats.get("calls", 0) + 1
        emit({"i": n, "kind": "call", "title": t["title"], "body": t["desc"], "tool": tid,
                      "method": t["method"], "path": t["path"], "args": args, "http": http, "ms": ms,
                      "risk": t["risk"], "human": t["needs_human"], "result": res,
                      "ok": bool(res.get("ok")), "summary": _summary(res, 260)})
    snap = runtime.snapshot()
    emit({"i": n + 1, "kind": "human", "title": "停在人工节点",
                  "body": "审批已发起，等待审批人处理；Agent 不会自己批准。",
                  "approval": snap.get("approval")})
    return _pack(question, scenario, "replay", steps, stats, t_start)


if __name__ == "__main__":
    os.makedirs(os.path.join(BASE, "_runs"), exist_ok=True)
    for q in ["帮我报销上周去上海的差旅，项目 P-8821 缺信息，该找谁补",
              "这个月市场部的预算还剩多少"]:
        out = run(q, "normal", "llm")
        print("\n=== ", q)
        for s in out["steps"]:
            if s["kind"] in ("think", "call", "final", "error", "human"):
                print(f"  [{s['kind']}] {s.get('body','')[:90]}")
                if s["kind"] == "call":
                    print(f"        -> {s['tool']} http={s['http']} ok={s['ok']}")
        print("  stats:", {k: out["stats"][k] for k in ("calls", "read", "write", "errors", "elapsed_ms")})
        json.dump(out, open(os.path.join(BASE, "_runs", f"run_{int(time.time())}.json"), "w", encoding="utf-8"),
                  ensure_ascii=False, indent=1)


