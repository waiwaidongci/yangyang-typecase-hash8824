"""领域层判废逻辑:固定样例 + 与逐标记枚举的暴力结果对照。"""
import random
from itertools import product

import pytest

from src.domain import verdict


def samples_of(codes):
    return [{"id": f"s{i + 1}", "code": code} for i, code in enumerate(codes)]


def brute_interval(samples, groups, receipts):
    ids = [row["id"] for row in samples]
    errors = []
    for bits in product((0, 1), repeat=len(ids)):
        mark = dict(zip(ids, bits))
        if any(mark[sid] != value for sid, value in receipts.items()):
            continue
        if any(sum(mark[m] for m in g["members"]) != g["defective"] for g in groups):
            continue
        by_code = {}
        for row in samples:
            by_code.setdefault(row["code"], []).append(mark[row["id"]])
        errors.append(sum(min(sum(v), len(v) - sum(v)) for v in by_code.values()))
    return (min(errors), max(errors)) if errors else None


def brute_choose(samples, groups, receipts, excluded=()):
    current = brute_interval(samples, groups, receipts)
    if current is None:
        return None
    width = current[1] - current[0]
    taken = set(receipts) | set(excluded)
    best = None
    for sid in sorted(row["id"] for row in samples if row["id"] not in taken):
        widths = []
        for value in (0, 1):
            outcome = brute_interval(samples, groups, {**receipts, sid: bool(value)})
            if outcome is not None:
                widths.append(outcome[1] - outcome[0])
        worst = max(widths)
        if best is None or (worst, sid) < best[0]:
            best = ((worst, sid), width - worst)
    return best


def test_no_evidence_interval():
    assert verdict.interval(samples_of(["X", "X", "Y", "Y"]), [], {}) == (0, 2)


def test_group_constraint_interval():
    samples = samples_of(["X", "X", "Y", "Y"])
    groups = [{"key": "g", "members": ["s1", "s2", "s3"], "defective": 2}]
    assert verdict.interval(samples, groups, {}) == (0, 2)


def test_receipts_pin_single_marking():
    samples = samples_of(["X", "X", "Y", "Y"])
    groups = [{"key": "g", "members": ["s1", "s2", "s3"], "defective": 2}]
    receipts = {"s1": True, "s2": False, "s3": True, "s4": False}
    assert verdict.interval(samples, groups, receipts) == (2, 2)


def test_infeasible_evidence_returns_none():
    samples = samples_of(["X", "X"])
    groups = [{"key": "g", "members": ["s1", "s2"], "defective": 2}]
    assert verdict.interval(samples, groups, {"s1": False}) is None
    assert verdict.feasible(samples, groups, {"s1": False}) is False


def test_conflicting_receipts_same_code_force_one_error():
    samples = samples_of(["X", "X"])
    assert verdict.interval(samples, [], {"s1": True, "s2": False}) == (1, 1)


def test_choose_prefers_guaranteed_shrink():
    samples = samples_of(["X", "X", "Y"])
    groups = [{"key": "g", "members": ["s1", "s2", "s3"], "defective": 1}]
    pick = verdict.choose(samples, groups, {})
    assert pick["sample_id"] == "s3"
    assert pick["width"] == 1
    assert pick["worst_case_width"] == 0
    assert pick["guaranteed_shrink"] == 1
    assert pick["candidates"] == 3


def test_choose_skips_checked_out_and_received():
    samples = samples_of(["X", "X", "Y"])
    groups = [{"key": "g", "members": ["s1", "s2", "s3"], "defective": 1}]
    assert verdict.choose(samples, groups, {}, excluded=["s3"])["sample_id"] in ("s1", "s2")
    assert verdict.choose(samples, groups, {"s3": True})["sample_id"] in ("s1", "s2")
    assert verdict.choose(samples, groups, {"s1": True, "s2": False, "s3": False}) is None


def test_choose_none_when_infeasible():
    samples = samples_of(["X", "X"])
    groups = [{"key": "g", "members": ["s1", "s2"], "defective": 2}]
    assert verdict.choose(samples, groups, {"s1": False}) is None


def test_validation_rejects_bad_input():
    samples = samples_of(["X", "X"])
    with pytest.raises(ValueError):
        verdict.interval(samples, [{"key": "g", "members": ["s1", "s9"], "defective": 1}], {})
    with pytest.raises(ValueError):
        verdict.interval(samples, [{"key": "g", "members": ["s1"], "defective": 2}], {})
    with pytest.raises(ValueError):
        verdict.interval(samples, [{"key": "g", "members": ["s1", "s1"], "defective": 1}], {})
    with pytest.raises(ValueError):
        verdict.interval(samples, [], {"s9": True})
    with pytest.raises(ValueError):
        verdict.interval([{"id": "s1", "code": "X"}, {"id": "s1", "code": "Y"}], [], {})


def random_case(rng):
    n = rng.randint(2, 9)
    samples = [{"id": f"s{i}", "code": rng.choice(("α", "β", "γ"))} for i in range(n)]
    ids = [row["id"] for row in samples]
    groups = []
    for g in range(rng.randint(0, 3)):
        members = rng.sample(ids, rng.randint(1, n))
        groups.append({"key": f"g{g}", "members": members, "defective": rng.randint(0, len(members))})
    receipts = {sid: bool(rng.getrandbits(1)) for sid in rng.sample(ids, rng.randint(0, min(3, n)))}
    return samples, groups, receipts


def test_interval_matches_brute_force():
    rng = random.Random(20261201)
    for _ in range(40):
        samples, groups, receipts = random_case(rng)
        assert verdict.interval(samples, groups, receipts) == brute_interval(samples, groups, receipts)


def test_choose_matches_brute_force():
    rng = random.Random(751)
    for _ in range(25):
        samples, groups, receipts = random_case(rng)
        open_pool = [row["id"] for row in samples if row["id"] not in receipts]
        excluded = rng.sample(open_pool, min(len(open_pool), rng.randint(0, 2)))
        pick = verdict.choose(samples, groups, receipts, excluded=excluded)
        want = brute_choose(samples, groups, receipts, excluded=excluded)
        if want is None:
            assert pick is None
        else:
            (worst, sid), shrink = want
            assert pick is not None
            assert pick["sample_id"] == sid
            assert pick["worst_case_width"] == worst
            assert pick["guaranteed_shrink"] == shrink
