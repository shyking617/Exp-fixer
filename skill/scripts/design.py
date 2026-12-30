"""Optional design checks. Call before filtering. No assumptions about the estimand."""

from collections import Counter, defaultdict
from math import isfinite
from numbers import Rational


def _valid_key(k):
    if isinstance(k, tuple):
        return bool(k) and all(_valid_key(v) for v in k)
    return isinstance(k, str) and bool(k.strip())


def _finite(v):
    if isinstance(v, bool):
        return False
    if isinstance(v, Rational):
        return True
    if hasattr(v, "is_finite"):
        return v.is_finite()
    return isfinite(v)


def assess(plan, observations, minimum, compute, *, allow_subset=False):
    """Rows: (unit, role, valid_bool, value). Return per-unit values and eligibility.
    compute(unit, valid_by_role) -> numeric value or None if undefined.
    Minimums count rows in the supplied unit, not independent replicates.
    """
    plan = list(plan)
    if not plan or not all(_valid_key(k) for k in plan) or len(plan) != len(set(plan)):
        raise ValueError("Expected a nonempty unique roster of text or tuple keys")
    if not minimum or not all(
        _valid_key(k) and type(n) == int and n >= 1 for k, n in minimum.items()
    ):
        raise ValueError("Specify minimum counts for required roles")
    if type(allow_subset) != bool:
        raise TypeError("allow_subset needs a boolean")
    by = {k: defaultdict(list) for k in plan}
    total = Counter()
    outside = []
    for i, (unit, role, valid, v) in enumerate(observations, 1):
        if type(valid) != bool:
            raise TypeError("Use an explicit validity test")
        if not _valid_key(unit) or unit not in by or role not in minimum:
            outside.append(i)
            continue
        total[unit] += 1
        if valid:
            by[unit][role].append(v)
    values, issues, counts = {}, {}, {}
    for u, roles in by.items():
        counts[u] = {r: len(roles[r]) for r in minimum}
        missing = [r for r, n in minimum.items() if counts[u][r] < n]
        if missing:
            issues[u] = (
                (
                    "absent"
                    if not total[u]
                    else "no_valid" if not any(counts[u].values()) else "insufficient"
                ),
                missing,
            )
            continue
        try:
            v = compute(u, dict(roles))
        except ZeroDivisionError:
            issues[u] = ("zero_denominator", [])
            continue
        if v is None or not _finite(v):
            issues[u] = ("undefined", [])
            continue
        values[u] = v
    scope = "full" if len(values) == len(plan) else "subset" if values else "none"
    authorized = not outside and (
        scope == "full" or (scope == "subset" and allow_subset)
    )
    return dict(
        values=values,
        issues=issues,
        scope=scope,
        can_decide=authorized,
        counts=counts,
        raw_counts={k: total[k] for k in plan},
        unmapped_rows=outside,
    )


def match(rows, before, after):
    """Pair on caller's design key after any authorised within-visit pooling.
    Rows are (key, visit, payload). Never choose among ambiguous matches.
    """
    if before == after:
        raise ValueError("Distinct visits required")
    by = defaultdict(lambda: {before: [], after: []})
    unmapped = []
    for i, (k, stage, payload) in enumerate(rows, 1):
        if not _valid_key(k) or stage not in (before, after):
            unmapped.append(i)
        else:
            by[k][stage].append(payload)
    pairs = {}
    review = {}
    for k, g in by.items():
        if len(g[before]) == len(g[after]) == 1:
            pairs[k] = (g[before][0], g[after][0])
        else:
            review[k] = (len(g[before]), len(g[after]))
    return dict(pairs=pairs, review=review, unmapped_rows=unmapped)
