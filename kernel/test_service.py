"""服务壳回归 —— 断言「run → 停人工 → approve → 续跑」这条链真的走通。

前置：`python -m kernel.service` 已在 8010 跑着（会真调 4B，约 40s/条）。
跑法：python -m kernel.test_service
"""
from __future__ import annotations

import json
import sys
import time
import urllib.request

B = "http://127.0.0.1:8010"
FAIL: list[str] = []


def ck(name, cond, extra=""):
    print(("PASS " if cond else "FAIL ") + name + (f"  {extra}" if extra else ""))
    if not cond:
        FAIL.append(name)


def post(p, b):
    r = urllib.request.Request(B + p, data=json.dumps(b).encode(), method="POST",
                               headers={"Content-Type": "application/json"})
    return json.loads(urllib.request.urlopen(r, timeout=30).read())


def get(p):
    return json.loads(urllib.request.urlopen(B + p, timeout=30).read())


def wait(tid, n=150):
    for _ in range(n):
        r = get(f"/k/trace/{tid}")
        if r.get("status") != "running":
            return r
        time.sleep(1.5)
    return {"status": "timeout"}


def main() -> int:
    try:
        h = get("/k/health")
    except Exception as e:
        print(f"服务没起（{e}）——先 python -m kernel.service")
        return 2
    ck("种子 1000 条且零问题", h["seed"] == 1000 and h["contract_problems"] == 0, str(h.get("seed")))
    ck("目录含接入且格式零问题", h["contracts"] >= 1000 and h.get("spec_problems", 0) == 0,
       "contracts=%s spec=%s" % (h.get("contracts"), h.get("spec_problems")))

    r = post("/k/run", {"goal": "把 CLM-2026-1208 这笔差旅报销核销掉", "scenario": "normal"})
    tid = r["trace_id"]
    res = wait(tid)
    ck("轨迹跑完", res.get("status") == "done", str(res)[:120])
    if res.get("status") != "done":
        print("\n1 项失败"); return 1
    tr = res["trace"]
    ck("trace 过合同校验", not res["validate_errors"], str(res["validate_errors"])[:120])
    ck("停在人工节点", tr["steps"][-1]["kind"] == "human")
    ck("画布边 = wait", res["view"]["steps"][-1]["edge"] == "wait")
    ck("落盘可读", bool(get(f"/k/traces?limit=5")["items"]))

    a = post("/k/approve", {"trace_id": tid, "decision": "approved"})
    ck("approve 另起一条轨迹", a["parent"] == tid and a["trace_id"] != tid)
    r2 = wait(a["trace_id"])
    ck("续跑跑完", r2.get("status") == "done")
    tr2 = r2["trace"]
    ck("续跑带 parent", tr2["policy"].get("parent") == tid)
    ck("续跑走出一条结论", tr2["steps"][-1]["kind"] == "final")
    ck("续跑也要过校验", not r2["validate_errors"], str(r2["validate_errors"])[:120])

    # 已知口径，如实打印：收尾闸是“审批核实 + 已通知”，不是“单据归档”
    claim = (tr2.get("world") or {}).get("claim", {}).get("status")
    appr = (tr2.get("world") or {}).get("approval", {}).get("status")
    print(f"NOTE 收尾口径：审批={appr} 单据={claim}（闸门放行的条件是前者，不是后者）")

    # 自描述 + 资产发现：扫描器要能发现我们自己的接口
    doc = get("/openapi.json")
    ck("服务自描述接口数", len(doc.get("paths") or {}) == 9, str(len(doc.get("paths") or {})))
    sc = post("/k/discover", {"target": "127.0.0.1", "ports": [8010], "max_hosts": 4})
    ck("扫描能识别出 openapi", any(a["proto"] == "openapi" for a in sc.get("assets") or []),
       str([(a["port"], a["proto"]) for a in sc.get("assets") or []]))
    as_ = get("/k/assets")
    ck("资产已落盘", as_["count"] > 0, str(as_["count"]))
    ui = urllib.request.urlopen(B + "/k/ui", timeout=10).read().decode("utf-8", "ignore")
    ck("服务台页面可访问", "资产发现" in ui and "模型池" in ui)

    print(f"\n{len(FAIL)} 项失败" if FAIL else "\n全部通过")
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())

