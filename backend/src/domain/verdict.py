"""同码同判下的废样判定:最少错判数区间与最稳的下一件领样。

外检先报各组废样数(同一印样可进多组),单件回单逐件到。真实废样标记须同时
满足各组废样数与已收回单;判定方对相同稀疏码必须同判。对某个真实标记,同码
同判的最少错判数等于各稀疏码内少数派件数之和。该值随可行的真实标记变化,
本模块给出其上下界,并挑出即使回单最不利也能把区间缩得最多的印样。
"""
import numpy as np
from scipy.optimize import Bounds, LinearConstraint, milp
from scipy.sparse import csc_matrix, lil_matrix


MAX_SAMPLES = 600
MAX_GROUPS = 200
EVAL_LIMIT = 200
SOLVER_OPTIONS = {"time_limit": 30.0, "mip_rel_gap": 0.0}


def _validate(samples, groups, receipts):
    ids = [row["id"] for row in samples]
    if not 1 <= len(ids) <= MAX_SAMPLES:
        raise ValueError(f"Sessions need 1..{MAX_SAMPLES} samples.")
    if len(set(ids)) != len(ids):
        raise ValueError("Sample IDs must be unique within a session.")
    if len(groups) > MAX_GROUPS:
        raise ValueError(f"Sessions allow at most {MAX_GROUPS} groups.")
    known = set(ids)
    for group in groups:
        members = group["members"]
        if not members:
            raise ValueError(f"Group {group['key']} must name at least one sample.")
        if len(set(members)) != len(members):
            raise ValueError(f"Group {group['key']} repeats a sample.")
        unknown = sorted(set(members) - known)
        if unknown:
            raise ValueError(f"Group {group['key']} names unknown samples: {', '.join(unknown[:3])}.")
        if not 0 <= group["defective"] <= len(members):
            raise ValueError(f"Group {group['key']} defective count is outside 0..{len(members)}.")
    unknown = sorted(set(receipts) - known)
    if unknown:
        raise ValueError(f"Receipts name unknown samples: {', '.join(unknown[:3])}.")


def _compile(samples, groups):
    """把组废样数约束与同码少数派度量编译成一套混合整数约束。

    变量布局: T_i(每件印样 0/1) | a_k(码 k 的 |2d_k-n_k|) | b_k(绝对值开关)。
    对任意可行解 a_k 恰等于 |2d_k-n_k|,故最小错判数 = (N - Σa_k) / 2。
    """
    ids = [row["id"] for row in samples]
    index = {sid: i for i, sid in enumerate(ids)}
    code_members = {}
    for i, row in enumerate(samples):
        code_members.setdefault(row["code"], []).append(i)
    codes = list(code_members.values())
    n, c = len(ids), len(codes)
    rows = len(groups) + 4 * c
    mat = lil_matrix((rows, n + 2 * c), dtype=float)
    lower = np.full(rows, -np.inf)
    upper = np.full(rows, np.inf)
    for g, group in enumerate(groups):
        for member in group["members"]:
            mat[g, index[member]] = 1.0
        lower[g] = upper[g] = group["defective"]
    row = len(groups)
    for k, members in enumerate(codes):
        size = len(members)
        a, b = n + k, n + c + k
        mat[row, a] = 1.0
        for i in members:
            mat[row, i] = -2.0
        lower[row] = -size
        row += 1
        mat[row, a] = 1.0
        for i in members:
            mat[row, i] = 2.0
        lower[row] = size
        row += 1
        mat[row, a] = 1.0
        mat[row, b] = -2.0 * size
        for i in members:
            mat[row, i] = -2.0
        upper[row] = -size
        row += 1
        mat[row, a] = 1.0
        mat[row, b] = 2.0 * size
        for i in members:
            mat[row, i] = 2.0
        upper[row] = 3.0 * size
        row += 1
    return {
        "ids": ids,
        "index": index,
        "n": n,
        "codes": len(codes),
        "constraint": LinearConstraint(csc_matrix(mat), lower, upper),
        "var_lb": np.zeros(n + 2 * len(codes)),
        "var_ub": np.array([1.0] * n + [float(len(m)) for m in codes] + [1.0] * len(codes)),
        "integrality": np.array([1] * n + [0] * len(codes) + [1] * len(codes)),
    }


def _minority_total(model, fixed, sense):
    """Σ_k |2d_k-n_k| 在回单固定下的最值;sense=+1 求最小,-1 求最大。不可行返回 None。"""
    n, c = model["n"], model["codes"]
    lb, ub = model["var_lb"].copy(), model["var_ub"].copy()
    for i, value in fixed.items():
        lb[i] = ub[i] = float(value)
    objective = np.zeros(n + 2 * c)
    objective[n:n + c] = sense
    result = milp(objective, integrality=model["integrality"], bounds=Bounds(lb, ub),
                  constraints=model["constraint"], options=SOLVER_OPTIONS)
    if result.status == 2:
        return None
    if result.status != 0 or result.x is None:
        raise RuntimeError(f"Verdict solver stopped with status {result.status}.")
    return sense * float(result.fun)


def _fixed(receipts, model):
    return {model["index"][sid]: int(value) for sid, value in receipts.items()}


def _interval(model, fixed):
    low = _minority_total(model, fixed, 1.0)
    if low is None:
        return None
    high = _minority_total(model, fixed, -1.0)
    n = model["n"]
    return (int(round((n - high) / 2)), int(round((n - low) / 2)))


def feasible(samples, groups, receipts):
    """是否存在同时满足各组废样数与全部回单的废样标记。"""
    _validate(samples, groups, receipts)
    model = _compile(samples, groups)
    return _minority_total(model, _fixed(receipts, model), 1.0) is not None


def interval(samples, groups, receipts):
    """同码同判最少错判数的 (下界, 上界);证据不可行(应停派)时返回 None。"""
    _validate(samples, groups, receipts)
    model = _compile(samples, groups)
    return _interval(model, _fixed(receipts, model))


def choose(samples, groups, receipts, excluded=()):
    """在未领且无回单的印样中,挑即使回单最不利也把区间缩得最多的一件。

    返回 None 表示没有可派候选,或证据已不可行(调用方先判停派)。
    """
    _validate(samples, groups, receipts)
    model = _compile(samples, groups)
    fixed = _fixed(receipts, model)
    current = _interval(model, fixed)
    if current is None:
        return None
    width = current[1] - current[0]
    taken = set(receipts) | set(excluded)
    frontier = sorted(sid for sid in model["ids"] if sid not in taken)
    total = len(frontier)
    if total > EVAL_LIMIT:
        frontier = frontier[:EVAL_LIMIT]
    best = None
    for sid in frontier:
        i = model["index"][sid]
        widths = []
        for value in (0, 1):
            outcome = _interval(model, {**fixed, i: value})
            if outcome is not None:
                widths.append(outcome[1] - outcome[0])
        if not widths:
            continue
        worst = max(widths)
        if best is None or (worst, sid) < (best["worst_case_width"], best["sample_id"]):
            best = {"sample_id": sid, "worst_case_width": worst}
    if best is None:
        return None
    return {
        **best,
        "lower": current[0],
        "upper": current[1],
        "width": width,
        "guaranteed_shrink": width - best["worst_case_width"],
        "candidates": total,
        "evaluated": len(frontier),
        "truncated": len(frontier) < total,
    }
