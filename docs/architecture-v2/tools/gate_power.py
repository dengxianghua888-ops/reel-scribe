#!/usr/bin/env python3
"""v2 判定门在计划样本量下的工作特性（二次评审 07 章引用）。

确定性运行（固定种子），输出 Markdown 表格，只依赖 numpy。

模型假设：
  * 成对盲选的聚类：每条素材（或评测单元实例）的真实胜率 ~ Beta(均值 p, 素材内相关 ICC)；
    每次判断以概率 t 为平局（记 0.5），否则以该素材胜率记胜。
    “真实胜率 w”指含平局半票的期望得分 (1 - t) * p + t / 2。
  * 门 A（v2 写法）：素材级均值 >= 60%，且素材层 bootstrap 95% 区间下界 > 50%。
  * 门 B（v2.1 提议）：素材层 bootstrap 95% 区间下界 > 55%。
  * 两段式（v2.1 提议）：先评 24 条；点估计 < 55% 判不过；99% 下界 > 55% 直接放行；
    否则补到 m2 条，按门 B 判。
  * 其余各节为闭式计算：Clopper-Pearson 下界、成对比较区间半宽、分批停抽的期望成本、Wilson 区间。

用法：
  python3 docs/architecture-v2/tools/gate_power.py            # 全部小节，约 1–2 分钟
  python3 docs/architecture-v2/tools/gate_power.py --quick    # 只跑闭式小节
"""

import argparse
import math

import numpy as np

SEED = 20261129


def simulate_scores(rng, m, k, p, rho, t):
    """Return the per-cluster mean score for m clusters with k judgments each."""
    if rho <= 0:
        pi = np.full(m, p)
    else:
        s = 1.0 / rho - 1.0
        pi = rng.beta(p * s, (1 - p) * s, size=m)
    ties = rng.random((m, k)) < t
    wins = rng.random((m, k)) < pi[:, None]
    return np.where(ties, 0.5, wins.astype(float)).mean(axis=1)


def boot_lower(rng, scores, q, boot):
    idx = rng.integers(0, scores.size, size=(boot, scores.size))
    return np.percentile(scores[idx].mean(axis=1), q)


def p_from_w(w, t):
    return (w - t / 2) / (1 - t)


def g2_section(sims, boot):
    rng = np.random.default_rng(SEED)
    designs = [
        ("多风格原写法 20 条 × 5 人", 20, 5),
        ("v2 最低 20 条 × 3 人", 20, 3),
        ("短剧 v2 最低 12 类 × 2 实例 × 3 人", 24, 3),
        ("05 章表 55 条 × 5 人", 55, 5),
        ("05 章表 86 条 × 5 人", 86, 5),
    ]
    targets = (0.50, 0.55, 0.60, 0.65, 0.70)
    print("### G2 放行概率：门 A（v2 写法）与门 B（下界 > 55%）\n")
    print("平局率 20%。每格为“门 A / 门 B”的放行概率。\n")
    print("| 设计 | ICC | 真实 50% | 55% | 60% | 65% | 70% |")
    print("| --- | --- | --- | --- | --- | --- | --- |")
    t = 0.2
    for name, m, k in designs:
        for rho in (0.1, 0.3):
            cells = []
            for w in targets:
                p = p_from_w(w, t)
                a = b = 0
                for _ in range(sims):
                    sc = simulate_scores(rng, m, k, p, rho, t)
                    lo50 = boot_lower(rng, sc, 2.5, boot)
                    a += sc.mean() >= 0.60 and lo50 > 0.50
                    b += lo50 > 0.55
                cells.append(f"{a / sims:.0%} / {b / sims:.0%}")
            print(f"| {name} | {rho} | " + " | ".join(cells) + " |")
    print()


def two_stage_section(sims, boot):
    rng = np.random.default_rng(SEED + 7)
    t = 0.2
    print("### 两段式门：先 24 条，必要时补到 m2 条\n")
    print("平局率 20%。最后一列为真实胜率 50% / 65% 时平均用到的素材数。\n")
    print("| ICC | 每条人数 | m2 | 真实 50% | 55% | 60% | 65% | 70% | 平均素材数 |")
    print("| --- | --- | --- | --- | --- | --- | --- | --- | --- |")
    for rho, k, m2 in ((0.1, 5, 56), (0.3, 5, 86), (0.3, 3, 100)):
        cells, used_at = [], {}
        for w in (0.50, 0.55, 0.60, 0.65, 0.70):
            p = p_from_w(w, t)
            ok = used = 0
            for _ in range(sims):
                s1 = simulate_scores(rng, 24, k, p, rho, t)
                if s1.mean() < 0.55:
                    used += 24
                    continue
                if boot_lower(rng, s1, 0.5, boot) > 0.55:
                    ok += 1
                    used += 24
                    continue
                s2 = np.concatenate([s1, simulate_scores(rng, m2 - 24, k, p, rho, t)])
                used += m2
                ok += boot_lower(rng, s2, 2.5, boot) > 0.55
            cells.append(f"{ok / sims:.0%}")
            used_at[w] = used / sims
        print(f"| {rho} | {k} | {m2} | " + " | ".join(cells) + f" | {used_at[0.50]:.0f} / {used_at[0.65]:.0f} |")
    print()


def icc_anova(scores):
    m, k = scores.shape
    grand = scores.mean()
    msb = k * ((scores.mean(axis=1) - grand) ** 2).sum() / (m - 1)
    msw = ((scores - scores.mean(axis=1, keepdims=True)) ** 2).sum() / (m * (k - 1))
    denom = msb + (k - 1) * msw
    return 0.0 if denom == 0 else (msb - msw) / denom


def icc_section(sims):
    rng = np.random.default_rng(SEED + 1)
    print("### 预试验估 ICC 的精度：10 条素材，真实胜率 60%，无平局\n")
    print("| 真实 ICC | 每条人数 | 估计值 10% 分位 | 中位 | 90% 分位 | 估计 < 0.05 的比例 |")
    print("| --- | --- | --- | --- | --- | --- |")
    for rho in (0.1, 0.3):
        s = 1.0 / rho - 1.0
        for k in (3, 5):
            est = []
            for _ in range(sims * 2):
                pi = rng.beta(0.6 * s, 0.4 * s, size=10)
                est.append(icc_anova((rng.random((10, k)) < pi[:, None]).astype(float)))
            est = np.array(est)
            q10, q50, q90 = np.percentile(est, [10, 50, 90])
            print(f"| {rho} | {k} | {q10:.2f} | {q50:.2f} | {q90:.2f} | {(est < 0.05).mean():.0%} |")
    print()


def cp_lower(x, n, alpha=0.05):
    """Two-sided Clopper-Pearson lower bound by bisection (no scipy)."""
    if x == 0:
        return 0.0

    def tail(p):
        return sum(math.comb(n, i) * p**i * (1 - p) ** (n - i) for i in range(x, n + 1))

    lo, hi = 0.0, 1.0
    for _ in range(80):
        mid = (lo + hi) / 2
        if tail(mid) > alpha / 2:
            hi = mid
        else:
            lo = mid
    return lo


def bounds_section():
    print("### 硬约束能宣称什么：Clopper–Pearson 95% 下界\n")
    print("| 观测 | 点估计 | 95% 下界 | 能排除的违规率 |")
    print("| --- | --- | --- | --- |")
    for x, n in ((30, 30), (29, 30), (90, 90), (88, 90), (300, 300)):
        lo = cp_lower(x, n)
        print(f"| {x}/{n} | {x / n:.1%} | {lo:.1%} | 高于 {1 - lo:.1%} |")
    print()


def paired_section():
    print("### 成对比较的 95% 区间半宽：差值接近 0 时约为 1.96 × √(不一致率 ÷ n)\n")
    print("| 实验 | 配对单位 n | 不一致率 10% | 20% | 30% | 方案中的判定差距 |")
    print("| --- | --- | --- | --- | --- | --- |")
    rows = (
        ("E3 路由瘦身（路由集）", 240, "不低于 3 个百分点"),
        ("E1 端到端 Oracle − Auto（单模型）", 20, "低于 2 个百分点停投路由"),
        ("E2 组合入口 pass^3（单模型）", 30, "提升 10 个百分点"),
        ("E5 场景卡有无（每张卡）", 20, "显著正效应"),
        ("E10 退役（每张卡）", 20, "差距小于 2 个百分点"),
    )
    for name, n, rule in rows:
        hw = [1.96 * math.sqrt(d / n) for d in (0.10, 0.20, 0.30)]
        print(f"| {name} | {n} | ±{hw[0]:.0%} | ±{hw[1]:.0%} | ±{hw[2]:.0%} | {rule} |")
    print()


def batching_section():
    print("### E9 先验：只靠“先发两条，无可用再补一条”能省多少\n")
    print("候选之间独立，每个镜头条件最多 3 条；两种发法的成功率相同。\n")
    print("| 单条可用概率 p | 一次发齐 | 分批期望 | 成功率 | 每个成功镜头条件的积分下降 |")
    print("| --- | --- | --- | --- | --- |")
    for p, label in (
        (0.25, "0.25（交石、问剑均 2/8）"),
        (0.375, "0.375（全场 9/24）"),
        (0.5, "0.50"),
        (0.625, "0.625（旧锔 5/8）"),
    ):
        b = 2.0 + (1 - p) ** 2
        print(f"| {label} | 3.00 条 | {b:.2f} 条 | {1 - (1 - p) ** 3:.0%} | {1 - b / 3:.0%} |")
    a = 3.0 / (1 - 0.75**3)
    b = (2.0 + 0.625**2) / (1 - 0.625**3)
    print(
        f"\n若发单前检查把 p 从 0.25 提到 0.375，再改为分批：每个成功镜头条件 {a:.2f} → {b:.2f} 条，"
        f"下降 {1 - b / a:.0%}。\n"
    )


def wilson(x, n, z=1.96):
    ph = x / n
    d = 1 + z * z / n
    c = ph + z * z / (2 * n)
    r = z * math.sqrt(ph * (1 - ph) / n + z * z / (4 * n * n))
    return (c - r) / d, (c + r) / d


def agreement_section():
    print("### E8：一致率的 Wilson 95% 区间\n")
    print("| 观测 | 点估计 | 区间 |")
    print("| --- | --- | --- |")
    for x, n in ((6, 7), (12, 16), (40, 48)):
        lo, hi = wilson(x, n)
        print(f"| {x}/{n} | {x / n:.0%} | {lo:.0%}–{hi:.0%} |")
    print()


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--quick", action="store_true", help="只输出闭式计算的小节")
    ap.add_argument("--sims", type=int, default=1000)
    ap.add_argument("--boot", type=int, default=1000)
    args = ap.parse_args()
    if not args.quick:
        g2_section(args.sims, args.boot)
        two_stage_section(args.sims, args.boot)
        icc_section(args.sims)
    bounds_section()
    paired_section()
    batching_section()
    agreement_section()


if __name__ == "__main__":
    main()
