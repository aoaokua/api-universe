"""内核自检 —— 不调模型，只证四件事：
1. 契约目录能加载且 1000 条全部过校验；
2. trace 能构造、能累加、能过 validate；
3. 执行器能真的打到世界并在失败时记 fail 边；
4. 闸门能拦住审批类，人工放行后才落一笔。

跑法：python -m kernel.selftest     （在工作目录 api-universe-demo 下）
"""
from __future__ import annotations

import sys

from . import adapters, contracts, core, ingest, spec, trace as T, view

FAIL = []


def ck(name, cond, extra=""):
    print(("PASS " if cond else "FAIL ") + name + (f"  {extra}" if extra and not cond else ""))
    if not cond:
        FAIL.append(name)


def main() -> int:
    cat = contracts.load("catalog.json")
    ck("契约条数=1000", len(cat) == 1000, f"实际 {len(cat)}")
    errs = contracts.validate(cat)
    ck("契约全过校验", not errs, str(errs[:3]))

    idx = contracts.index(cat)
    appr = [c for c in cat if c["risk"] == "approve"]
    ck("审批类都带 needs_human", all(c["needs_human"] for c in appr), f"{len(appr)} 条")
    ck("闸门策略：审批类 ask",
       contracts.gate_policy(idx["fin.expense.approval_flow.approve"]) == "ask")
    ck("闸门策略：读类 pass", contracts.gate_policy(idx["fin.expense.claim.detail"]) == "pass")

    # --- 参数格式 v2 ---
    v2 = [spec.upgrade(c) for c in cat]
    req_no_ex = [n for c in v2 for n in (c["params"].get("required") or [])
                 if (c["params"]["properties"].get(n) or {}).get("example") is None]
    ck("参数格式：必填字段都有示例", not req_no_ex, str(req_no_ex[:3]))
    ck("参数格式：spec 体检零问题", not any(spec.lint(c) for c in v2))
    ck("写操作自动带 reason",
       all("reason" in c["params"]["properties"] for c in v2 if c["risk"] in ("write", "approve")))

    # --- 接入器 ---
    mini = {"openapi": "3.0", "info": {"title": "vendor"}, "paths": {
        "/vendor/{vendor_id}": {"get": {"tags": ["vendor"], "operationId": "getVendor",
            "parameters": [{"name": "vendor_id", "in": "path", "required": True,
                            "schema": {"type": "string"}}]}},
        "/vendor/approve": {"post": {"tags": ["vendor"], "operationId": "approveVendor",
            "requestBody": {"content": {"application/json": {"schema": {"type": "object",
                "properties": {"vendor_id": {"type": "string"}}}}}}}}}}
    got = ingest.from_openapi(mini, prefix="erpv", owner="采购")
    ck("OpenAPI 导入条数对", len(got) == 2, str(len(got)))
    ck("导入：读判 read / 审批判 approve+需人工",
       got[0]["risk"] == "read" and got[1]["risk"] == "approve" and got[1]["needs_human"])
    ck("导入：必填字段带示例", all(f.get("example") is not None for c in got
                                  for f in c["params"]["properties"].values()))
    ck("导入：审计零问题", not ingest.audit(got)["contract_errors"]
       and not ingest.audit(got)["spec_issues"])
    merged, rep = ingest.merge(v2, got)
    ck("合并：1000 + 2", len(merged) == 1002 and len(rep["added"]) == 2, str(rep))

    # --- 模型网关 ---
    from .llm import ModelGateway
    g = ModelGateway()
    prov = g.providers()
    ck("模型后端 >= 5 类", len(prov) >= 5, f"{len(prov)} 个")
    ck("key 只存环境变量名，不落明文", all("api_key" not in c for c in prov.values()))
    ck("本地 4B 关闭思考（避免 4B 思考卡死）", prov["local-4b"].get("think") is False)

    # --- 资产发现（纯函数，不打网络） ---
    from . import discover
    ck("网段展开：/24 → 254 台", len(discover.expand_target("10.0.0.0/24")) == 254,
       str(len(discover.expand_target("10.0.0.0/24"))))
    ck("单机/多机解析", discover.expand_target("127.0.0.1") == ["127.0.0.1"]
       and discover.expand_target("1.2.3.4,5.6.7.8") == ["1.2.3.4", "5.6.7.8"])
    ck("OpenAPI 文档识别", discover._looks_openapi({"openapi": "3.0.1", "paths": {}}) == "openapi")
    ck("Swagger 文档识别", discover._looks_openapi({"swagger": "2.0", "paths": {}}) == "swagger")
    ck("非文档 JSON 不误判", discover._looks_openapi({"ok": True}) == "")
    ck("WSDL 识别",
       discover._looks_wsdl('<?xml version="1.0"?><definitions xmlns="http://schemas.xmlsoap.org/wsdl/"/>'))
    ck("端口分类：3306=数据库 / 9092=消息",
       3306 in discover.DB_PORTS and 9092 in discover.MQ_PORTS)
    ck("端口范围：8000-8100,8443", discover.parse_ports("8000-8010,8443") ==
       list(range(8000, 8011)) + [8443])
    ck("端口范围：单段最多 256 个", len(discover.parse_ports("1-9999")) <= 257)
    ck("文档里的方法+路径能抽出来",
       [e["method"] for e in discover.doc_endpoints(
           {"paths": {"/a": {"get": {}, "post": {}}, "/b": {"delete": {}}}})] ==
       ["GET", "POST", "DELETE"])

    # 台账往返：导出 → 标注 → 导回
    from . import ledger
    a1 = {"host": "10.0.0.5", "port": 8080, "proto": "openapi",
          "endpoints_list": {"via": "doc", "endpoints": [
              {"method": "GET", "path": "/api/item/{id}"},
              {"method": "POST", "path": "/api/item/create"}]}}
    a2 = {"host": "10.0.0.5", "port": 0, "proto": "web",
          "endpoints_list": {"via": "html+js", "endpoints": ["/api/guess", "/api/stat"]}}
    csv_text = ledger.to_csv([a1, a2])
    ck("台账导出带 BOM（Excel 不乱码）", csv_text.startswith("\ufeff"))
    got, err = ledger.parse(csv_text)
    ck("台账能读回来", not err and len(got) == 4, f"{len(got)} 行 err={err}")
    ck("台账默认不替人勾（全是 n）",
       [r["是否接入"] for r in got] == ["n", "n", "n", "n"],
       str([r["是否接入"] for r in got]))
    # 已经在目录里的，导出时标 y（表示"当前状态"，不是建议）
    already = ledger.to_csv([a1], [{"domain": "led_10005_8080", "path": "/api/item/{id}"}])
    re_got, _ = ledger.parse(already)
    ck("已在目录里的导出为 y", [r["是否接入"] for r in re_got] == ["y", "n"],
       str([r["是否接入"] for r in re_got]))
    marked = [dict(r) for r in got]
    marked[0]["是否接入"] = "y"
    marked[1]["是否接入"] = "y"
    made, skipped = ledger.to_contracts(marked)
    ck("人明确标 y 才注册", len(made) == 2 and len(skipped) == 2,
       f"导 {len(made)} / 跳 {len(skipped)}")
    ck("路径参数成为必填字段",
       any("id" in ((c.get("params") or {}).get("required") or []) for c in made))
    m1, _ = ledger.to_contracts(marked)
    m2, _ = ledger.to_contracts(marked, m1)
    ck("台账重复导入幂等（id 不变）", [c["id"] for c in m2] == [c["id"] for c in m1])
    ck("台账导入格式零问题", not any(spec.lint(c) for c in made))

    # 台账里标 del = 下线（与注册共用同一张表）
    rows_del = [dict(r) for r in got]
    rows_del[0]["是否接入"] = "del"
    dl = ledger.deletions(rows_del)
    ck("台账标 del → 产生一条下线指令（按域名+路径匹配）",
       len(dl) == 1 and dl[0]["prefix"] == "led_10005_8080" and dl[0]["path"] == "/api/item/{id}",
       str(dl))
    ok2, _sk2 = ledger.to_contracts(rows_del)
    ck("台账全是 del/n 时一条都不注册（不会顺手把扫到的全灌进目录）", len(ok2) == 0,
       f"注册 {len(ok2)} 条")

    tr = T.new_trace("演示：核销一笔差旅报销")
    T.append(tr, T.step("route", "意图路由"))
    T.append(tr, T.call_step("fin.expense.claim.detail", "GET", "/fin/expense/claim/detail",
                             {"claim_id": "CLM-2026-1208"}, 200, True, ms=12))
    T.append(tr, T.call_step("common.project_master.detail", "GET", "/fin/expense/project/detail",
                             {"project_id": "P-8821"}, 503, False, ms=9))
    ck("边语义：成功=ok", T.edge_of(tr["steps"][1]) == "ok")
    ck("边语义：失败=fail", T.edge_of(tr["steps"][2]) == "fail")
    v = view.to_view(tr); ck("画布字段齐", all(k in v["steps"][1] for k in ("i","kind","title","body","edge","tool","http","ok")) and v["steps"][1]["edge"]=="ok")
    ck("trace 过校验", not T.validate(tr), str(T.validate(tr)[:3]))

    bad = T.new_trace("x")
    T.append(bad, {"kind": "call", "title": "缺字段"})
    ck("坏 trace 能被抓出来", bool(T.validate(bad)))

    import runtime
    runtime.reset("normal")
    world = adapters.DemoWorld(runtime)
    ok_res = world.execute(idx["fin.expense.claim.detail"], {"claim_id": "CLM-2026-1208"})
    ck("执行器打通世界", ok_res.http == 200 and ok_res.ok, f"http={ok_res.http}")

    runtime.reset("timeout")          # 该场景下 project.detail 首次 503
    bad_res = world.execute(idx["common.project_master.detail"], {"project_id": "P-8821"})
    ck("执行器如实报错", not bad_res.ok and bad_res.http >= 500, f"http={bad_res.http}")

    # 已知缺陷，如实记录：runtime 不校验主键，给错单号也返回成功。
    # 真实网关必须挡这一层，否则闸门闸的是空气（见 README「未解」）。
    runtime.reset("normal")
    soft = world.execute(idx["fin.expense.claim.detail"], {"claim_id": "CLM-XXXX"})
    print(f"NOTE 已知缺陷：runtime 不校验主键，未知单号仍返回 http={soft.http} / ok={soft.ok}")

    asked = {"n": 0, "allow": False}

    def asker(c, a):
        asked["n"] += 1
        return asked["allow"]

    class NoPlanner:
        def next_action(self, tr, catalog, state):
            return core.PlannedAction("giveup", text="自检不编排")

    orch = core.Orchestrator(cat, world, NoPlanner(), core.Gate(asker=asker))
    tr2 = T.new_trace("演示：提交审批")
    s = orch.call(tr2, "fin.expense.approval_flow.approve", {"claim_id": "CLM-2026-1208"})
    ck("审批类停在人工", s.get("kind") == "human" and asked["n"] == 1, f"kind={s.get('kind')}")
    ck("没有代批的 call 记录", not any(x.get("kind") == "call" for x in tr2["steps"]))

    asked["allow"] = True
    tr3 = orch.resume(tr2, approved=True)
    ck("人工放行后才落一笔", any(x.get("kind") == "call" and x.get("human") for x in tr3["steps"]))
    ck("续跑后 trace 仍合格", not T.validate(tr3))

    runtime.reset("normal")
    print(f"\n{len(FAIL)} 项失败" if FAIL else "\n全部通过")
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())







