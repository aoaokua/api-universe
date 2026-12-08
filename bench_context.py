# -*- coding: utf-8 -*-
"""
上下文经济学：把 1000 条契约全塞给模型，要多少上下文？召回 16 条又要多少？

这个脚本只做度量，不调聊天模型。检索走真实的 Retriever（BM25 + bge，索引缓存命中则秒开，
embed 不可用时自动降级为纯 BM25），所以"召回 16 条"是真的 16 条，不是随便挑的。

跑法：python bench_context.py
输出：控制台读数 + bench_context.json（README 里的数字来自这里，可复跑核对）
"""
import json, os, re, sys, math

BASE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(BASE, "bench_context.json")

_CJK = re.compile(r"[\u4e00-\u9fff]")
QUERY = "帮我报销上周去上海的差旅，报销单里项目 P-8821 缺信息，该找谁补"


def dumps(obj):
    """紧凑序列化：这是真正发给模型的那个字节流，不是给人看的缩进版。"""
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"))


def est_tokens(s):
    """
    粗估 token 数（不是 tokenizer 实测，别当精确值用）：
    中日韩字符按 1 汉字 ≈ 1.2 token 的常见比例折算，其余字符按 4 字符/ token。
    这个口径偏保守（结构符号多算一点），只用来判断"装得下 / 装不下"这个量级问题。
    """
    cjk = len(_CJK.findall(s))
    other = len(s) - cjk
    return int(math.ceil(cjk / 1.2 + other / 4.0))


def field_brief(name, spec):
    """把一个参数字段压成一行：名字:类型:必填/可选。"""
    if not isinstance(spec, dict):
        return name
    t = spec.get("type", "?")
    req = "" if spec.get("required") else "?"
    return f"{name}:{t}{req}"


def brief(c):
    """给模型看的精简表示：只留"要挑它、要填它"必须知道的东西。"""
    props = (c.get("params") or {}).get("properties") or {}
    fields = ",".join(field_brief(k, v) for k, v in props.items())
    return (f"{c['id']}|{c['risk']}|{c.get('method','')} {c.get('path','')}"
            f"|{c.get('title','')}|{c.get('desc','')}"
            f"|{fields}")


def measure(catalog):
    """三种表示，同一套度量。"""
    rows = {}

    full_contracts = "\n".join(dumps(c) for c in catalog)
    rows["all_1000_full_contracts"] = {
        "count": len(catalog),
        "chars": len(full_contracts),
        "est_tokens": est_tokens(full_contracts),
    }

    full_briefs = "\n".join(brief(c) for c in catalog)
    rows["all_1000_briefs"] = {
        "count": len(catalog),
        "chars": len(full_briefs),
        "est_tokens": est_tokens(full_briefs),
    }
    return rows, {"full_contracts": full_contracts, "briefs": full_briefs}


def recall(catalog, k=16):
    """真跑一次混合召回，返回 top-k 契约。"""
    try:
        from retrieval import Retriever
    except Exception as e:
        print(f"[bench] 无法导入 retrieval（{e}），退化为按域均匀抽样", file=sys.stderr)
        return catalog[:k], "sampled"

    r = Retriever(catalog)
    try:
        r.build_index()   # 缓存命中则秒回；失败会自动降级 BM25，不抛
    except Exception as e:
        print(f"[bench] build_index 异常（{e}），继续用字面检索", file=sys.stderr)
    hits = r.topk(QUERY, k=k, per_obj=2)
    return hits, ("hybrid" if r.vecs is not None else "bm25")


def main():
    cat = json.load(open(os.path.join(BASE, "catalog_v2.json"), encoding="utf-8"))
    rows, blobs = measure(cat)

    hits, mode = recall(cat)
    k = len(hits)
    recall_contracts = "\n".join(dumps(c) for c in hits)
    recall_briefs = "\n".join(brief(c) for c in hits)
    rows["recall_k_full_contracts"] = {"count": k, "chars": len(recall_contracts),
                                       "est_tokens": est_tokens(recall_contracts)}
    rows["recall_k_briefs"] = {"count": k, "chars": len(recall_briefs),
                               "est_tokens": est_tokens(recall_briefs)}

    full_tok = rows["all_1000_full_contracts"]["est_tokens"]
    rec_tok = rows["recall_k_briefs"]["est_tokens"] or 1
    ctx32k = 32768

    print(f"检索模式：{mode}  查询：{QUERY[:24]}...")
    print(f"{'表示':<28}{'条数':>6}{'字符':>12}{'≈tokens':>12}")
    for name, v in rows.items():
        print(f"{name:<28}{v['count']:>6}{v['chars']:>12,}{v['est_tokens']:>12,}")
    print()
    print(f"全量完整契约 ≈ {full_tok:,} tokens，需要约 {math.ceil(full_tok/ctx32k)} 个 32k 上下文窗口")
    print(f"召回 {k} 条精简表示 ≈ {rec_tok:,} tokens，"
          f"占 32k 窗口的 {rec_tok/ctx32k*100:.1f}%")
    print(f"体积比：{rows['all_1000_full_contracts']['chars'] / max(1, rows['recall_k_briefs']['chars']):.0f}×"
          f"（全量完整契约 vs 召回{k}条精简）")

    data = {
        "query": QUERY,
        "retrieval_mode": mode,
        "k": k,
        "rows": rows,
        "ratios": {
            "all_full_vs_recall_brief": round(
                rows["all_1000_full_contracts"]["chars"] /
                max(1, rows["recall_k_briefs"]["chars"]), 1),
            "all_brief_vs_recall_brief": round(
                rows["all_1000_briefs"]["chars"] /
                max(1, rows["recall_k_briefs"]["chars"]), 1),
        },
        "windows_32k_needed": math.ceil(full_tok / ctx32k),
        "recall_share_of_32k": round(rec_tok / ctx32k * 100, 1),
        "token_estimate_note": "cjk/1.2 + other/4，粗估，非 tokenizer 实测",
        "recalled_ids": [h["id"] for h in hits],
    }
    json.dump(data, open(OUT, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    print(f"\n已写出 {os.path.relpath(OUT, BASE)}")


if __name__ == "__main__":
    main()
