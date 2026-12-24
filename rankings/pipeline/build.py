#!/usr/bin/env python3
"""Step 2 of the weekly rebuild: turn the matched sources into MAT's rankings.

  python build.py --sources ../data/2026-10-19/sources.json --out ../v2/2026-10-19.json

For every kind of work x quality bar: which model, at which effort, with or
without a second model checking, clears the bar at the lowest expected cost
per finished job inside the bar's time limit. Every assumption is a named
constant below; the method is written up in rankings/README.md.
"""
import argparse, json, math, os, statistics as st
from collections import defaultdict

HERE = os.path.dirname(os.path.abspath(__file__))

# ───────────────────────── assumptions ─────────────────────────
TIERS = [
    dict(id="draft",    zh="草稿", en="Draft",    bar=0.60, cap=45,  b=22, review=False),
    dict(id="usable",   zh="可用", en="Usable",   bar=0.80, cap=90,  b=34, review=False),
    dict(id="deliver",  zh="交付", en="Deliver",  bar=0.92, cap=240, b=44, review=False),
    dict(id="critical", zh="关键", en="Critical", bar=0.97, cap=600, b=48, review=True),
]
SLOPE = 4.0           # Intelligence Index points per logit: p = sigmoid((score - b) / SLOPE)
REVIEW_EASE = 3.0     # judging an answer is ~3 points easier than producing it
MAX_RETRIES = 2       # a rejected answer is redone at most twice
W_GENERAL = 0.4       # weight of the general Intelligence Index in every text domain
PROFILE = {"agents": (20000, 4000), "search": (40000, 3000), "reasoning": (15000, 4000),
           "writing": (12000, 3000), "factuality": (25000, 1500), "coding": (20000, 6000),
           "instructionFollowing": (8000, 1500), "vision": (12000, 1500)}
THINK_MULT = {"agents": 1.5, "search": 1.0, "reasoning": 2.0, "writing": 0.6, "factuality": 1.0,
              "coding": 2.0, "instructionFollowing": 0.6, "vision": 0.8}
EFFORT_SENS = {"agents": 1.0, "search": 0.8, "reasoning": 1.0, "writing": 0.3, "factuality": 0.6,
               "coding": 1.0, "instructionFollowing": 0.5, "vision": 0.6}
OVERHEAD_S = {"search": 12.0}
DEFAULT_OVERHEAD_S = 1.0
REVIEW_OUT = 600
CATEGORIES = ["agents", "search", "reasoning", "writing", "factuality", "coding", "instructionFollowing", "vision"]

# Fine-grained task profiles. These are routing views over the public
# benchmarks above, not a second hand-written model ranking. A profile keeps
# the evidence it uses so the app can explain why a model was selected and can
# fall back to the parent board when a source has no coverage.
TASK_PROFILES = [
    dict(id="chat_general", board="writing", kind="answer", title="General chat", titleZh="通用对话",
         description="A useful answer with a natural voice and clear instructions.",
         sources=[("arena_overall", .35), ("arena_chinese", .25), ("arena_instruction_following", .20), ("eqbench_creative_writing", .20)]),
    dict(id="fact_qa", board="factuality", kind="answer", title="Factual Q&A", titleZh="事实问答",
         description="Answer a concrete question while avoiding unsupported facts.",
         sources=[("aa_omniscience", .70), ("arena_overall", .15), ("aa_lcr", .15)]),
    dict(id="web_retrieval", board="search", kind="find", title="Web research", titleZh="网页检索",
         description="Find current information and cite sources.",
         sources=[("arena_search", .35), ("aa_lcr", .25), ("aa_omniscience", .20), ("arena_agent", .20)]),
    dict(id="long_context_research", board="search", kind="find", title="Long-context research", titleZh="长文研究",
         description="Read many pages or a long document and synthesize evidence.",
         sources=[("aa_lcr", .35), ("arena_search", .20), ("arena_agent", .20), ("aa_omniscience", .15), ("aa_gdpval", .10)]),
    dict(id="multi_source_research", board="search", kind="find", title="Multi-source research", titleZh="多来源研究",
         description="Search several angles, cross-check sources and assemble a complete answer.",
         sources=[("arena_search", .25), ("aa_lcr", .25), ("arena_agent", .20), ("aa_gdpval", .15), ("aa_omniscience", .15)]),
    dict(id="comparison_recommendation", board="reasoning", kind="think", title="Comparison and recommendation", titleZh="比较与推荐",
         description="Compare options, weigh trade-offs and make a reasoned recommendation.",
         sources=[("arena_math", .20), ("aa_hle", .20), ("aa_omniscience", .20), ("arena_instruction_following", .15), ("arena_overall", .25)]),
    dict(id="math_reasoning", board="reasoning", kind="think", title="Math reasoning", titleZh="数学推理",
         description="Solve equations, proofs, probability and quantitative problems.",
         sources=[("arena_math", .40), ("vals_proofbench", .30), ("aa_hle", .20), ("scale_hle_diamond", .10)]),
    dict(id="science_reasoning", board="reasoning", kind="think", title="Science reasoning", titleZh="科学推理",
         description="Reason over scientific evidence, mechanisms and causal claims.",
         sources=[("aa_hle", .35), ("scale_hle_diamond", .20), ("arena_math", .25), ("vals_proofbench", .20)]),
    dict(id="coding_software", board="coding", kind="make", title="Software coding", titleZh="软件编程",
         description="Implement or change software in a repository.",
         sources=[("arena_coding", .25), ("vals_swebench", .25), ("vals_terminal_bench_4", .20), ("aa_terminal_bench_40", .15), ("vals_terminal_bench_2_1", .15)]),
    dict(id="coding_web", board="coding", kind="make", title="Web coding", titleZh="网页开发",
         description="Build or edit HTML, CSS, JavaScript and web applications.",
         sources=[("arena_webdev", .30), ("arena_coding", .20), ("vals_terminal_bench_4", .20), ("vals_swebench", .15), ("vals_terminal_bench_2_1", .15)]),
    dict(id="code_debugging", board="coding", kind="make", title="Code debugging", titleZh="代码调试",
         description="Find regressions, diagnose failures and repair an existing repository.",
         sources=[("vals_swebench", .30), ("vals_terminal_bench_4", .25), ("aa_terminal_bench_40", .20), ("arena_coding", .15), ("vals_terminal_bench_2_1", .10)]),
    dict(id="writing_longform", board="writing", kind="make", title="Long-form writing", titleZh="长文写作",
         description="Write a coherent article, report, story or proposal.",
         sources=[("arena_creative_writing", .55), ("eqbench_creative_writing", .25), ("arena_overall", .20)]),
    dict(id="writing_editing", board="instructionFollowing", kind="make", title="Editing and rewriting", titleZh="编辑改写",
         description="Rewrite, proofread, summarize or preserve a requested format.",
         sources=[("arena_instruction_following", .45), ("arena_overall", .25), ("arena_chinese", .15), ("aa_lcr", .15)]),
    dict(id="translation", board="writing", kind="make", title="Translation", titleZh="翻译",
         description="Translate while preserving meaning, tone and formatting.",
         sources=[("arena_chinese", .40), ("arena_instruction_following", .30), ("arena_overall", .20), ("eqbench_creative_writing", .10)]),
    dict(id="chinese_dialogue", board="writing", kind="answer", title="Chinese dialogue", titleZh="中文对话",
         description="Answer in natural Chinese with context-sensitive tone.",
         sources=[("arena_chinese", .50), ("arena_instruction_following", .20), ("arena_overall", .20), ("eqbench_creative_writing", .10)]),
    dict(id="structured_extraction", board="instructionFollowing", kind="crunch", title="Structured extraction", titleZh="结构化抽取",
         description="Extract fields, classify records and return a schema exactly.",
         sources=[("arena_instruction_following", .45), ("aa_lcr", .25), ("arena_overall", .20), ("aa_omniscience", .10)]),
    dict(id="data_extraction", board="instructionFollowing", kind="crunch", title="Data extraction", titleZh="数据抽取",
         description="Turn tables, files or repeated records into clean structured data.",
         sources=[("arena_instruction_following", .40), ("aa_lcr", .25), ("arena_overall", .20), ("aa_omniscience", .15)]),
    dict(id="data_analysis", board="reasoning", kind="crunch", title="Data analysis", titleZh="数据分析",
         description="Analyze tables, compute results and explain decisions from data.",
         sources=[("arena_math", .35), ("arena_instruction_following", .20), ("aa_lcr", .20), ("aa_hle", .15), ("arena_overall", .10)]),
    dict(id="document_understanding", board="vision", kind="find", title="Document understanding", titleZh="文档理解",
         description="Read scans, PDFs, forms, tables and document layouts.",
         sources=[("arena_document", .40), ("arena_vision", .30), ("vals_mmmu", .15), ("aa_mmmu", .15)]),
    dict(id="vision_qa", board="vision", kind="find", title="Image Q&A", titleZh="图片问答",
         description="Answer questions about photos, screenshots, diagrams and charts.",
         sources=[("arena_vision", .50), ("vals_mmmu", .20), ("aa_mmmu", .20), ("arena_document", .10)]),
    dict(id="agent_tool_use", board="agents", kind="operate", title="Tool use", titleZh="工具操作",
         description="Operate apps, files, terminals and connected services step by step.",
         sources=[("aa_gdpval", .35), ("vals_index", .25), ("arena_agent", .20), ("vals_terminal_bench_4", .20)]),
    dict(id="image_generation", board="imageGeneration", kind="draw", title="Image generation", titleZh="图片生成",
         description="Create an image from a text brief.", sources=[("arena_text_to_image", .60), ("arena_image_edit", .40)]),
    dict(id="image_edit", board="imageGeneration", kind="draw", title="Image editing", titleZh="图片编辑",
         description="Edit or transform an existing image.",
         sources=[("arena_image_edit", .70), ("arena_text_to_image", .30)]),
]

# Which sources make up each kind of work, and how much each counts.
# aa_* come from the Artificial Analysis row for the model's anchor effort.
SOURCES = {
    "agents": [("aa_gdpval", .5), ("vals_index", .25), ("arena_agent", .25)],
    "coding": [("vals_terminal_bench_4", .3), ("arena_webdev", .25), ("arena_coding", .15),
               ("aa_terminal_bench_40", .1), ("vals_swebench", .1), ("vals_terminal_bench_2_1", .1)],
    # 2026-10-24 · research is finding, reading and getting it right: Arena
    # Search scores few models (most were ranked on Arena Text alone, a chat
    # score), so the agentic-work, long-reading and knowledge sources AA
    # already publishes join it. MAT's comparison test (C1/C7) showed the
    # search board ranking a chat score, not research.
    "search": [("arena_search", .35), ("aa_gdpval", .2), ("arena_agent", .15), ("aa_omniscience", .15),
               ("aa_lcr", .15), ("arena_overall", .1)],
    "reasoning": [("arena_math", .4), ("vals_proofbench", .3), ("aa_hle", .2), ("scale_hle_diamond", .1)],
    "writing": [("arena_creative_writing", .5), ("arena_chinese", .3), ("eqbench_creative_writing", .2)],
    "factuality": [("aa_omniscience", 1.0)],
    "instructionFollowing": [("arena_instruction_following", .8), ("aa_ifbench", .2)],
    "vision": [("arena_vision", .5), ("arena_document", .2), ("vals_mmmu", .15), ("aa_mmmu", .15)],
}
AA_BENCH = {"aa_gdpval": "gdpval", "aa_omniscience": "omniscience", "aa_hle": "hle", "aa_ifbench": "ifbench", "aa_lcr": "lcr",
            "aa_mmmu": "mmmuPro", "aa_terminal_bench_40": "terminalBench40"}
LABEL = {"aa_lcr": "AA Long Context Reasoning", "aa_gdpval": "GDPval-AA", "vals_index": "Vals Index", "arena_agent": "Arena Agent",
         "vals_terminal_bench_4": "Terminal-Bench 4.0 (Vals)", "arena_webdev": "Arena WebDev", "arena_coding": "Arena Coding",
         "aa_terminal_bench_40": "Terminal-Bench 4.0 (AA)", "vals_swebench": "SWE-bench Verified", "vals_terminal_bench_2_1": "Terminal-Bench 2.1",
         "arena_search": "Arena Search", "arena_overall": "Arena Text", "arena_math": "Arena Math", "vals_proofbench": "ProofBench",
         "aa_hle": "Humanity's Last Exam (AA)", "scale_hle_diamond": "HLE-Diamond (Scale)",
         "arena_creative_writing": "Arena Creative Writing", "arena_chinese": "Arena Chinese",
         "eqbench_creative_writing": "EQ-Bench Creative Writing", "aa_omniscience": "AA-Omniscience",
         "arena_instruction_following": "Arena Instruction Following", "aa_ifbench": "IFBench",
         "arena_vision": "Arena Vision", "arena_document": "Arena Document", "vals_mmmu": "MMMU-Pro (Vals)", "aa_mmmu": "MMMU-Pro (AA)",
         "arena_text_to_image": "Arena Text-to-Image", "arena_image_edit": "Arena Image Edit"}
# 2026-10-21 · a source that measures general ability, not this kind of work.
# It still counts toward the score, but not as evidence for the domain.
PROXY = {"arena_overall"}
# How far to lean against a model the domain's own sources have not measured:
# the score used is a lower confidence bound, score − K × (share of the
# domain's own sources missing) × σ, where σ is how far, across the models
# that WERE measured, the domain score strays from the general Index. A
# model known only by its general Index is assumed one σ worse than that
# Index alone suggests (Hugo 10-21: Gemini 4 Argon topped Search with no
# search score at all).
UNCERT_K = 1.0
# 2026-10-24 · MAT's own comparison test as one more source (measured.json,
# written by MATDemo/tools/export-measured.py): models working alone on the
# test's tasks, judged blind. It only counts in a kind of work once at least
# MEASURED_MIN_MODELS models were measured there, each on MEASURED_MIN_N tasks
# or more, and then weighs MEASURED_W next to the public sources — a check on
# them, not a replacement (only models already paid for take part).
MEASURED_W = 0.25
MEASURED_MIN_MODELS = 4
MEASURED_MIN_N = 3
# 2026-10-25 · …and more once the evidence is there (Hugo: the ranking's
# credibility is the next lever). The full validation of 10-25 judged every
# model 9–15 times per kind of work on MAT's own tasks — the closest evidence
# to the work MAT staffs — so with a median of MEASURED_FULL_N tasks or more
# per model the source weighs MEASURED_W_FULL (scaled linearly in between).
MEASURED_W_FULL = 0.6
MEASURED_FULL_N = 9
IMG_SRC = [("arena_text_to_image", .6), ("arena_image_edit", .4)]
IMG_B = {"draft": -1.5, "usable": -0.5, "deliver": 0.4, "critical": 1.0}
IMG_SLOPE = 0.5


def sigmoid(x):
    return 1 / (1 + math.exp(-x))


def build(reg, src, include_local=False):
    if not src.get("status", {}).get("aa", {}).get("ok"):
        raise ValueError("Artificial Analysis fetch failed. Keeping the previous ranking.")
    models = {m["id"]: dict(m) for m in reg["models"]}
    fails_plan = set(reg.get("failsPlanChecks", []))
    notes = []

    # ── prices: AA list price, else OpenRouter, else the registry's override
    price_src = {}
    for mid, m in models.items():
        if m.get("image") or m.get("local"):
            continue
        aa_rows = src["aa"].get(mid, [])
        pr = next((r for r in aa_rows if r.get("pin") is not None and r.get("pout") is not None), None)
        orr = src.get("openrouter", {}).get(mid)
        if pr:
            m["pin"], m["pout"], price_src[mid] = pr["pin"], pr["pout"], "artificialanalysis.ai"
            if pr.get("pcache") is not None:
                m["pcache"] = pr["pcache"]
            if orr and orr["pout"] and pr["pout"] and abs(orr["pout"] - pr["pout"]) / pr["pout"] > 0.25:
                notes.append(f"{m['name']}: OpenRouter's cheapest route charges ${orr['pin']:.2f}/${orr['pout']:.2f}, list price ${pr['pin']:g}/${pr['pout']:g}")
        elif m.get("priceOverride"):
            o = m["priceOverride"]
            m["pin"], m["pout"], price_src[mid] = o["pin"], o["pout"], o.get("src", "registry")
        elif orr:
            m["pin"], m["pout"], price_src[mid] = orr["pin"], orr["pout"], "openrouter.ai"

    # ── effort variants
    variants = defaultdict(list)
    for mid, rows in src["aa"].items():
        if mid not in models:
            continue
        for r in rows:
            variants[mid].append(dict(effort=r["effort"], ii=r.get("ii"), tps=r.get("tps"), ttft=r.get("ttft"),
                                      e2e=r.get("e2e"), cpt=r.get("costPerTask"), est=bool(r.get("iiEstimated")), row=r))

    def think_from_e2e(v):
        if v["e2e"] is None or not v["tps"]:
            return None
        return max(0.0, (v["e2e"] - 0.8) * v["tps"] - 500)

    ratios = []
    for mid, vs in variants.items():
        pout = models[mid].get("pout") or 0
        for v in vs:
            t = think_from_e2e(v)
            if t and v["cpt"] and pout:
                ratios.append(t / (v["cpt"] / pout * 1e6))
    # Last observed median before AA retired the end-to-end field.
    k_think = st.median(ratios) if ratios else 0.0131
    if not ratios:
        notes.append("Reasoning tokens, latency and cost are estimates using the 2026-10-24 median conversion factor.")

    all_tps = [v["tps"] for vs in variants.values() for v in vs if v["tps"]]
    if not all_tps or min(all_tps) <= 0:
        raise ValueError("No usable positive generation speed data. Keeping the previous ranking.")
    if not any(v["ii"] is not None for vs in variants.values() for v in vs):
        raise ValueError("No matched Intelligence Index scores. Check the model registry.")
    for mid, vs in variants.items():
        pout = models[mid].get("pout") or 0
        fam = [v["tps"] for v in vs if v["tps"]]
        for v in vs:
            v["think"], v["thinkEst"] = think_from_e2e(v), False
            if v["think"] is None:
                sib = [s for s in vs if s is not v and think_from_e2e(s) is not None and s["cpt"]]
                if sib and v["cpt"]:
                    s = min(sib, key=lambda s: abs((s["ii"] or 0) - (v["ii"] or 0)))
                    v["think"] = think_from_e2e(s) * v["cpt"] / s["cpt"]
                elif v["cpt"] and pout:
                    v["think"] = k_think * v["cpt"] / pout * 1e6
                else:
                    v["think"] = 1500.0
                v["thinkEst"] = True
            if not v["tps"]:
                v["tps"], v["tpsEst"] = (st.median(fam) if fam else st.median(all_tps)), True
                if not fam:
                    notes.append(f"{models[mid]['name']}: no speed measured yet; using the median of all models")
    for mid, m in models.items():
        if m.get("local"):
            for v in variants.get(mid, []):
                v["tps"] = m.get("localTps") or v["tps"]
        if not m.get("image") and mid not in variants:
            variants[mid] = [dict(effort="default", ii=None, tps=m.get("localTps") or (st.median(all_tps) if all_tps else 60),
                                  ttft=None, e2e=None, cpt=None, est=True, think=1500.0, thinkEst=True, tpsEst=True, row={})]
    for mid in variants:
        variants[mid] = [v for v in variants[mid] if v["effort"] != "max"] or variants[mid]

    def anchor(mid):
        vs = variants.get(mid, [])
        for e in ["high", "default", "xhigh", "medium"]:
            for v in vs:
                if v["effort"] == e and v["ii"] is not None:
                    return v
        vs2 = [v for v in vs if v["ii"] is not None]
        return max(vs2, key=lambda v: v["ii"]) if vs2 else None

    general = {mid: anchor(mid)["ii"] for mid in models if anchor(mid)}

    # ── benchmark tables, AA ones read at the anchor effort
    scores = {k: dict(v) for k, v in src["bench"].items()}
    for key, field in AA_BENCH.items():
        scores[key] = {}
        for mid in models:
            a = anchor(mid)
            if a and a["row"].get(field) is not None:
                scores[key][mid] = a["row"][field]

    def equate(key):
        xs = scores.get(key, {})
        both = [m for m in xs if m in general]
        if len(both) < 4:
            return {}
        mx, sx = st.mean(xs[m] for m in both), st.pstdev(xs[m] for m in both)
        mg, sg = st.mean(general[m] for m in both), st.pstdev(general[m] for m in both)
        return {} if sx == 0 else {m: mg + sg * (v - mx) / sx for m, v in xs.items()}

    # ── MAT's own measurements, where there are enough of them
    sources = {c: list(v) for c, v in SOURCES.items()}
    measured_used = {}
    mpath = os.path.join(HERE, "measured.json")
    if os.path.exists(mpath):
        meas = json.load(open(mpath)).get("categories", {})
        for cat, rows in meas.items():
            ok = {m: r["score"] for m, r in rows.items() if r["n"] >= MEASURED_MIN_N and m in models}
            if cat in sources and len(ok) >= MEASURED_MIN_MODELS:
                key = f"mat_{cat}"
                scores[key] = ok
                LABEL[key] = "MAT comparison test"
                med_n = st.median(rows[m]["n"] for m in ok)
                w = MEASURED_W + (MEASURED_W_FULL - MEASURED_W) * min(1.0, max(0.0, (med_n - MEASURED_MIN_N) / (MEASURED_FULL_N - MEASURED_MIN_N)))
                sources[cat].append((key, round(w, 3)))
                measured_used[cat] = sorted(ok)
            elif cat in sources and ok:
                notes.append(f"MAT comparison test, {cat}: {len(ok)} model(s) measured, {MEASURED_MIN_MODELS} needed before it counts")

    theta, coverage, signals = defaultdict(dict), defaultdict(dict), defaultdict(dict)
    spread = {}
    for cat, srcs in sources.items():
        eq = {s: equate(s) for s, _ in srcs}
        own_w = sum(w for s, w in srcs if s not in PROXY) or 1.0
        # how far this domain's own scores stray from the general Index
        resid = []
        for mid in general:
            got = [(w, eq[s][mid]) for s, w in srcs if s not in PROXY and mid in eq[s]]
            if got:
                resid.append(sum(w * x for w, x in got) / sum(w for w, _ in got) - general[mid])
        sigma = st.pstdev(resid) if len(resid) >= 4 else 0.0
        spread[cat] = round(sigma, 2)
        for mid, m in models.items():
            if m.get("image"):
                continue
            num = den = own = 0.0
            sig = []
            for s, w in srcs:
                if mid in eq[s]:
                    num += w * eq[s][mid]; den += w
                    if s not in PROXY:
                        own += w
                    v = scores[s][mid]
                    sig.append(f"{LABEL.get(s, s)} {v:.3g}" if isinstance(v, float) and abs(v) < 10 else f"{LABEL.get(s, s)} {v:.0f}")
            if mid in general:
                num += W_GENERAL * general[mid]; den += W_GENERAL
            if den == 0:
                continue
            cov = own / own_w
            theta[cat][mid] = num / den - UNCERT_K * (1 - cov) * sigma
            coverage[cat][mid], signals[cat][mid] = round(cov, 2), sig

    def can_do(cat, mid):
        m = models[mid]
        priced = m.get("local") or (m.get("pin") is not None and m.get("pout") is not None)
        return priced and not m.get("image") and not (cat == "vision" and not m.get("reads"))

    def p_pass(th, b):
        return sigmoid((th - b) / SLOPE)

    def seat(cat, mid, v, reviewing=False):
        m = models[mid]
        pin, pout = (0.0, 0.0) if m.get("local") else (m.get("pin") or 0.0, m.get("pout") or 0.0)
        tin, tout = PROFILE[cat]
        think = v["think"] * THINK_MULT[cat]
        if reviewing:
            tin, tout, think = tin + tout, REVIEW_OUT, think * 0.7
        return (tin * pin + (tout + think) * pout) / 1e6, OVERHEAD_S.get(cat, DEFAULT_OVERHEAD_S) + (tout + think) / (v["tps"] or 50)

    def vtheta(cat, mid, v):
        a = anchor(mid)
        base = theta[cat][mid]
        return base if (a is None or v["ii"] is None) else base + EFFORT_SENS[cat] * (v["ii"] - a["ii"])

    boards = []
    for cat in CATEGORIES:
        cands = []
        for mid in theta[cat]:
            if not can_do(cat, mid) or (cat == "agents" and mid in fails_plan):
                continue
            if models[mid].get("local") and not include_local:
                continue   # free only on a Mac that has it: the app adds these back per person
            for v in variants[mid]:
                c, t = seat(cat, mid, v)
                cands.append(dict(m=mid, effort=v["effort"], th=vtheta(cat, mid, v), c=c, t=t, v=v))
        rows = []
        for mid in sorted(theta[cat], key=lambda x: -theta[cat][x]):
            if not can_do(cat, mid):
                continue
            vs = []
            for v in variants[mid]:
                th = vtheta(cat, mid, v); c, t = seat(cat, mid, v)
                vs.append(dict(effort=v["effort"], score=round(th, 1), p={T["id"]: round(p_pass(th, T["b"]), 3) for T in TIERS},
                               c=round(c, 5), t=round(t, 1), est=bool(v.get("est")),
                               costEstimated=bool(v.get("thinkEst") or v.get("tpsEst"))))
            rows.append(dict(m=mid, score=round(theta[cat][mid], 1), coverage=coverage[cat][mid], sig=signals[cat][mid],
                             est=coverage[cat][mid] < 0.3, why=("failsPlanChecks" if cat == "agents" and mid in fails_plan else None),
                             variants=vs))
        picks = {}
        for T in TIERS:
            opts = []
            for x in cands:
                p = p_pass(x["th"], T["b"])
                if not T["review"]:
                    opts.append(dict(exec=x, rev=None, P=p, cost=x["c"], time=x["t"]))
                for r in cands:
                    if r["m"] == x["m"]:
                        continue
                    pr = p_pass(r["th"], T["b"] - REVIEW_EASE)
                    rc, rt = seat(cat, r["m"], r["v"], reviewing=True)
                    q = (1 - p) * pr
                    rounds = sum(q ** i for i in range(MAX_RETRIES + 1))
                    opts.append(dict(exec=x, rev=r, P=p * rounds, cost=(x["c"] + rc) * rounds, time=(x["t"] + rt) * rounds))
            ok = sorted([o for o in opts if o["P"] >= T["bar"] and o["time"] <= T["cap"]], key=lambda o: (round(o["cost"], 6), o["time"]))

            def fmt(o):
                d = dict(m=o["exec"]["m"], effort=o["exec"]["effort"], P=round(o["P"], 3), cost=round(o["cost"], 5), time=round(o["time"], 1))
                if o["rev"]:
                    d["reviewer"], d["reviewerEffort"] = o["rev"]["m"], o["rev"]["effort"]
                return d
            seen, top = set(), []
            for o in ok:
                if o["exec"]["m"] not in seen:
                    seen.add(o["exec"]["m"]); top.append(fmt(o))
            front, best_t = [], float("inf")
            for o in ok:
                if o["time"] < best_t - 1e-9:
                    front.append(fmt(o)); best_t = o["time"]
            best = None
            if not ok:
                inside = [o for o in opts if o["time"] <= T["cap"]]
                if inside:
                    best = fmt(max(inside, key=lambda o: (round(o["P"], 3), -o["cost"])))
            picks[T["id"]] = dict(cheapest=top, frontier=front, fastest=front[-1] if front else None,
                                  feasible=len(ok), bestEffort=best)
        boards.append(dict(category=cat, rows=rows, picks=picks))

    # ── image generation
    img = [mid for mid, m in models.items() if m.get("image")]
    z = {}
    for s, w in IMG_SRC:
        xs = {m: scores[s][m] for m in img if m in scores.get(s, {})}
        if len(xs) < 3:
            continue
        mu, sd = st.mean(xs.values()), st.pstdev(xs.values())
        for m, v in xs.items():
            z.setdefault(m, []).append((w, (v - mu) / sd))
    img_th = {m: sum(w * v for w, v in l) / sum(w for w, _ in l) for m, l in z.items()}
    img_rows, img_picks = [], {}
    for m in sorted(img_th, key=lambda x: -img_th[x]):
        img_rows.append(dict(m=m, score=round(img_th[m], 2),
                             sig=[f"{LABEL[s]} {scores[s][m]:.0f}" for s, _ in IMG_SRC if m in scores.get(s, {})],
                             p={t: round(sigmoid((img_th[m] - b) / IMG_SLOPE), 3) for t, b in IMG_B.items()},
                             c=models[m].get("perImage"), t=models[m].get("secondsPerImage")))
    for T in TIERS:
        opts = []
        for m in img_th:
            ppi, sec = models[m].get("perImage"), models[m].get("secondsPerImage") or 20
            if ppi is None:
                continue
            p = sigmoid((img_th[m] - IMG_B[T["id"]]) / IMG_SLOPE)
            for k in (1, 2, 3):
                opts.append(dict(m=m, k=k, P=round(1 - (1 - p) ** k, 3), cost=round(k * ppi + (0.003 if k > 1 else 0), 4),
                                 time=sec + (6 if k > 1 else 0)))
        ok = sorted([o for o in opts if o["P"] >= T["bar"] and o["time"] <= T["cap"]], key=lambda o: (o["cost"], o["time"]))
        seen, top = set(), []
        for o in ok:
            if o["m"] not in seen:
                seen.add(o["m"]); top.append(o)
        img_picks[T["id"]] = dict(cheapest=top, fastest=min(ok, key=lambda o: o["time"]) if ok else None, feasible=len(ok))
    boards.append(dict(category="imageGeneration", rows=img_rows, picks=img_picks))

    out_models = []
    for mid, m in sorted(models.items()):
        d = {k: m.get(k) for k in ["id", "name", "maker", "image", "local", "reads", "pin", "pcache", "pout",
                                    "perImage", "secondsPerImage", "match", "deprecated", "priceNote"] if m.get(k) is not None}
        if mid in variants and not m.get("image"):
            d["variants"] = [dict(effort=v["effort"], ii=v["ii"] and round(v["ii"], 1), tps=v["tps"] and round(v["tps"], 1),
                                  thinkTokens=round(v["think"]), e2e=v["e2e"] and round(v["e2e"], 1),
                                  est=bool(v.get("thinkEst") or v.get("tpsEst") or v.get("est")))
                             for v in variants[mid]]
        d["priceSource"] = price_src.get(mid)
        out_models.append(d)

    # ── fine-grained task profiles
    # Keep the profile rows alongside the broad boards. The app can select a
    # profile from the planner's task type, then use the same model ids and
    # prices as the normal board route. Scores are recomputed from the public
    # source weights above, with the same general-index fallback and uncertainty
    # penalty used by the broad boards.
    eq_cache = {key: equate(key) for key in scores}

    def profile_rows(profile):
        board = profile["board"]
        if board == "imageGeneration":
            z = {}
            used = []
            for source, weight in profile["sources"]:
                xs = {m: scores.get(source, {}).get(m) for m in models
                      if models[m].get("image") and scores.get(source, {}).get(m) is not None}
                if len(xs) < 3:
                    continue
                mu, sd = st.mean(xs.values()), st.pstdev(xs.values())
                if sd == 0:
                    continue
                used.append(source)
                for m, value in xs.items():
                    z.setdefault(m, []).append((weight, (value - mu) / sd))
            rows = []
            for m, values in z.items():
                score = sum(w * v for w, v in values) / sum(w for w, _ in values)
                ppi = models[m].get("perImage")
                sec = models[m].get("secondsPerImage")
                rows.append(dict(m=m, score=round(score, 2), coverage=round(sum(w for w, _ in values) / max(0.001, sum(w for _, w in profile["sources"])), 2),
                                 sig=[f"{LABEL[s]} {scores[s][m]:.0f}" for s, _ in profile["sources"] if m in scores.get(s, {})],
                                 est=len(used) < len(profile["sources"]),
                                 why=None,
                                 p={t: round(sigmoid((score - b) / IMG_SLOPE), 3) for t, b in IMG_B.items()},
                                 c=ppi, t=sec))
            return sorted(rows, key=lambda r: (-r["score"], r["m"]))
        srcs = [(s, w) for s, w in profile["sources"] if eq_cache.get(s)]
        own_w = sum(w for s, w in srcs if s not in PROXY) or sum(w for _, w in srcs) or 1.0
        sigma = spread.get(board, 0.0)
        rows = []
        for mid, model in models.items():
            if not can_do(board, mid):
                continue
            num = den = own = 0.0
            sig = []
            for source, weight in srcs:
                value = eq_cache[source].get(mid)
                if value is None:
                    continue
                num += weight * value
                den += weight
                if source not in PROXY:
                    own += weight
                raw = scores.get(source, {}).get(mid)
                if raw is not None:
                    label = LABEL.get(source, source)
                    sig.append(f"{label} {raw:.3g}" if isinstance(raw, float) and abs(raw) < 10
                               else f"{label} {raw:.0f}")
            if mid in general:
                num += W_GENERAL * general[mid]
                den += W_GENERAL
            if den == 0:
                continue
            coverage = own / own_w
            base = num / den - UNCERT_K * (1 - coverage) * sigma
            profile_variants = []
            anchor_row = anchor(mid)
            for v in variants[mid]:
                delta = 0.0
                if anchor_row and v.get("ii") is not None and anchor_row.get("ii") is not None:
                    delta = EFFORT_SENS.get(board, 1.0) * (v["ii"] - anchor_row["ii"])
                th = base + delta
                c, t = seat(board, mid, v)
                profile_variants.append(dict(
                    effort=v["effort"], score=round(th, 1),
                    p={T["id"]: round(p_pass(th, T["b"]), 3) for T in TIERS},
                    c=round(c, 5), t=round(t, 1),
                    est=bool(v.get("est")), costEstimated=bool(v.get("thinkEst") or v.get("tpsEst"))))
            rows.append(dict(m=mid, score=round(base, 1), coverage=round(coverage, 2), sig=sig,
                             est=coverage < 0.3,
                             why=("failsPlanChecks" if board == "agents" and mid in fails_plan else None),
                             variants=profile_variants))
        return sorted(rows, key=lambda r: (-r["score"], r["m"]))

    task_profiles = []
    for profile in TASK_PROFILES:
        def source_available(source):
            if profile["board"] == "imageGeneration":
                # Image benchmarks are normalized in image_profile_rows and
                # do not enter the text-model equate cache.
                return sum(1 for mid in img if scores.get(source, {}).get(mid) is not None) >= 3
            return bool(eq_cache.get(source))

        available = [s for s, _ in profile["sources"] if source_available(s)]
        task_profiles.append(dict(
            sourceKind="public_benchmarks", updated=src["fetched"],
            id=profile["id"], board=profile["board"], kind=profile["kind"],
            title=profile.get("title"), titleZh=profile.get("titleZh"),
            description=profile.get("description"), capabilities=profile.get("capabilities", []),
            availableSources=available,
            missingSources=[s for s, _ in profile["sources"] if s not in available],
            sources=[dict(id=s, weight=w, label=LABEL.get(s, s)) for s, w in profile["sources"]],
            rows=profile_rows(profile)))

    return dict(
        version=2, revision=1, fetched=src["fetched"], sourceKind="public_benchmarks",
        sources={k: {kk: s.get(kk) for kk in ["ok", "url", "updated", "staleSince", "subset", "category", "matched"] if s.get(kk) is not None}
                 for k, s in src["status"].items()},
        attribution=["Arena leaderboard data (lmarena-ai/leaderboard-dataset), CC BY 4.0",
                     "Artificial Analysis (artificialanalysis.ai)", "Vals AI (vals.ai)", "Scale Labs (labs.scale.com)", "EQ-Bench (eqbench.com)"],
        tiers=[{k: T[k] for k in ["id", "zh", "en", "bar", "cap", "b", "review"]} for T in TIERS],
        method=dict(proxy=sorted(PROXY), uncertK=UNCERT_K, spread=spread, slope=SLOPE, maxRetries=MAX_RETRIES, reviewEase=REVIEW_EASE, wGeneral=W_GENERAL, profile=PROFILE,
                    thinkMult=THINK_MULT, effortSens=EFFORT_SENS, sources={k: v for k, v in sources.items()},
                    measured=dict(weight=MEASURED_W, minModels=MEASURED_MIN_MODELS, minTasks=MEASURED_MIN_N, used=measured_used),
                    kThink=round(k_think, 4), imageSources=IMG_SRC, imageB=IMG_B, imageSlope=IMG_SLOPE),
        notes=notes, models=out_models, boards=boards, taskProfiles=task_profiles)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--sources", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--include-local", action="store_true")
    a = ap.parse_args()
    reg = json.load(open(os.path.join(HERE, "registry.json")))
    try:
        res = build(reg, json.load(open(a.sources)), include_local=a.include_local)
    except ValueError as exc:
        ap.error(str(exc))
    os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
    json.dump(res, open(a.out, "w"), ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    print("built", len(res["models"]), "models,", sum(len(b["rows"]) for b in res["boards"]), "rows")


if __name__ == "__main__":
    main()
