# -*- coding: utf-8 -*-
"""
混合检索：中文二元组 BM25（字面）+ bge-large-zh 向量（语义）。
1000 个接口不可能全塞给模型，先召回 10~15 个再让它选——这是"工具选择"的真实做法。
"""
import json, os, math, re, hashlib, urllib.request, threading, time

BASE = os.path.dirname(os.path.abspath(__file__))
OLLAMA = os.environ.get("DEMO_OLLAMA", "http://127.0.0.1:11435")
EMBED_MODEL = "quentinz/bge-large-zh-v1.5:latest"
CACHE = os.path.join(BASE, "index_cache.json")

_CJK = re.compile(r"[\u4e00-\u9fff]+")
_ASCII = re.compile(r"[a-zA-Z0-9_]+")

def tokens(text):
    text = text.lower()
    out = []
    for run in _CJK.findall(text):
        out.extend(list(run))
        out.extend([run[i:i+2] for i in range(len(run)-1)])
    out.extend([w for w in _ASCII.findall(text) if len(w) > 1])
    return out

# 业务别名：让"报销""差标""待办"这类口语能落到具体对象上
ALIAS = {
 "claim": "报销 报账 费用报销 报销单 单据 退单",
 "travel_request": "出差申请 差旅申请 行程 出差单",
 "invoice": "发票 票据 电子发票 缺票 补票",
 "policy": "差旅标准 差标 费用标准 报销标准 制度",
 "per_diem": "补助 补贴 出差补助",
 "payment": "付款 支付 打款 付款单",
 "budget_occupation": "预算占用 占用 冻结额度",
 "project_master": "项目主数据 项目档案 项目编码 成本归属 项目号",
 "cc_master": "成本中心",
 "approval": "审批 签批 会签 待办 审批流 催办",
 "notify": "通知 提醒 推送 消息",
 "budget": "预算 额度",
 "execution": "预算执行 预算余额 可用额度 剩余预算 花了多少",
 "vendor": "供应商 厂商",
 "employee": "员工 人员 组织 部门",
 "payment_request": "付款申请 请款",
 "reconcile": "核对 对账 一致",
}

def doc_of(t):
    alias = ALIAS.get(t["object_key"], "")
    return f"{t['domain_cn']} {t['object']} {alias} {t['action_cn']} {t['title']} {t['desc']}"

class Retriever:
    def __init__(self, catalog):
        self.catalog = catalog
        self.docs = [doc_of(t) for t in catalog]
        self.tok = [tokens(d) for d in self.docs]
        self.N = len(self.docs)
        self.df = {}
        for toks in self.tok:
            for w in set(toks):
                self.df[w] = self.df.get(w, 0) + 1
        self.avgdl = sum(len(t) for t in self.tok) / self.N
        self.vecs = None
        self.norms = None
        self.ready = False
        self.embed_error = None
        self.lock = threading.Lock()

    # ---------- BM25 ----------
    def bm25(self, q, k1=1.2, b=0.75):
        qt = tokens(q)
        scores = [0.0] * self.N
        for w in qt:
            if w not in self.df:
                continue
            idf = math.log(1 + (self.N - self.df[w] + 0.5) / (self.df[w] + 0.5))
            for i, toks in enumerate(self.tok):
                tf = toks.count(w)
                if not tf:
                    continue
                dl = len(toks)
                scores[i] += idf * tf * (k1 + 1) / (tf + k1 * (1 - b + b * dl / self.avgdl))
        return scores

    # ---------- embedding ----------
    def _embed_batch(self, texts):
        body = json.dumps({"model": EMBED_MODEL, "input": texts}, ensure_ascii=False).encode()
        req = urllib.request.Request(f"{OLLAMA}/api/embed", data=body,
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=120) as r:
            return json.loads(r.read())["embeddings"]

    def build_index(self, batch=24, force=False):
        with self.lock:
            if self.ready and not force:
                return
            hashes = [hashlib.md5(d.encode()).hexdigest() for d in self.docs]
            if not force and os.path.exists(CACHE):
                try:
                    c = json.load(open(CACHE, encoding="utf-8"))
                    if c.get("model") == EMBED_MODEL and c.get("count") == self.N and c.get("hashes") == hashes:
                        self._set_vectors(c["vectors"])
                        return
                except Exception:
                    pass
            vectors = []
            try:
                for i in range(0, self.N, batch):
                    vectors.extend(self._embed_batch(self.docs[i:i+batch]))
            except Exception as e:
                self.embed_error = f"{type(e).__name__}: {e}"
                self.ready = True   # 降级为纯字面检索
                print("[retrieval] embedding 失败，降级 BM25：", self.embed_error)
                return
            self._set_vectors(vectors)
            json.dump({"model": EMBED_MODEL, "count": self.N, "hashes": hashes,
                       "vectors": [[round(x, 4) for x in v] for v in vectors]},
                      open(CACHE, "w", encoding="utf-8"))
            print(f"[retrieval] 索引就绪：{self.N} 条，维度 {len(vectors[0])}")

    def _set_vectors(self, vectors):
        self.vecs = vectors
        self.norms = [math.sqrt(sum(x*x for x in v)) or 1.0 for v in vectors]
        self.ready = True

    def _cos(self, qv, i):
        qn = math.sqrt(sum(x*x for x in qv)) or 1.0
        return sum(a*b for a, b in zip(qv, self.vecs[i])) / (qn * self.norms[i])

    # ---------- 混合 ----------
    def topk(self, query, k=12, domain=None, domains=None, per_obj=2, obj_boost=False):
        lex = self.bm25(query)
        mx = max(lex) or 1.0
        lex = [x / mx for x in lex]
        sem = [0.0] * self.N
        if self.vecs is not None:
            try:
                qv = self._embed_batch([query])[0]
                sem = [self._cos(qv, i) for i in range(self.N)]
            except Exception as e:
                self.embed_error = str(e)
        if self.vecs is not None:
            score = [0.35 * lex[i] + 0.65 * max(0.0, sem[i]) for i in range(self.N)]
        else:
            score = lex
        allow = None
        if domains:
            allow = set(domains)
        if obj_boost:
            # 问题里点名了某个对象（如"发起审批"），该对象下的动作优先
            for i, row in enumerate(self.catalog):
                if row["object"] and row["object"] in query:
                    score[i] *= 1.35
        order = sorted(range(self.N), key=lambda i: -score[i])
        # 同一对象最多 per_obj 个动作进短名单，避免"一个对象占满前八名"
        out, per = [], {}
        for i in order:
            row = self.catalog[i]
            if allow is not None and row["domain_cn"] not in allow:
                continue
            if domain and row["domain"] != domain:
                continue
            if score[i] <= 0:
                break
            ok_ = row["object_key"]
            if per.get(ok_, 0) >= per_obj:
                continue
            per[ok_] = per.get(ok_, 0) + 1
            t = dict(row)
            t["_score"] = round(score[i], 4)
            t["_lex"] = round(lex[i], 3)
            t["_sem"] = round(sem[i], 3)
            out.append(t)
            if len(out) >= k:
                break
        return out

def load_catalog():
    return json.load(open(os.path.join(BASE, "catalog.json"), encoding="utf-8"))

if __name__ == "__main__":
    cat = load_catalog()
    t0 = time.time()
    r = Retriever(cat)
    r.build_index()
    print(f"index {time.time()-t0:.1f}s")
    for q in ["帮我报销上周去上海的差旅，项目信息不全",
              "这个月市场部的预算还剩多少",
              "给供应商付款前要核对哪些东西"]:
        print("\nQ:", q)
        for t in r.topk(q, 8):
            print(f"  {t['_score']:.3f} (L{t['_lex']:.2f}/S{t['_sem']:.2f})  {t['id']}  {t['title']}")
