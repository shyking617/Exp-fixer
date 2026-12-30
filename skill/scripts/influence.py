"""One row per independent unit. Descriptive sensitivity, never excludes data."""

import argparse, sys, json
from fractions import Fraction as Q
from decimal import Decimal
from verify import table, need


def value(s):
    d = Decimal(s)
    need(d.is_finite() and abs(d.adjusted()) <= 500, "Invalid magnitude")
    return Q(d)


def summarize(rows, ref, test):
    need(ref and test and ref != test, "Two distinct arms")
    totals = {ref: Q(), test: Q()}
    n = {ref: 0, test: 0}
    ids = set()
    for k, g, x in rows:
        need(k.strip() and k not in ids and g in totals, f"Key/arm error: {k} {g}")
        ids.add(k)
        n[g] += 1
        totals[g] += value(x)
    need(all(n.values()), "Missing group")

    def effect(omit=None):
        avg = {g: totals[g] / n[g] for g in totals}
        if omit:
            k, g, x = omit
            if n[g] < 2:
                return dict(omitted=k, reason="empty arm")
            avg[g] = (totals[g] - value(x)) / (n[g] - 1)
        delta = avg[test] - avg[ref]
        rel = 100 * delta / avg[ref] if avg[ref] > 0 else None
        return dict(
            omitted=omit[0] if omit else None,
            means={g: str(v) for g, v in avg.items()},
            delta=str(delta),
            change_pct=str(rel) if rel is not None else None,
        )

    return dict(
        reference=ref,
        test=test,
        n=n,
        primary=effect(),
        leave_one_out=[effect(r) for r in rows],
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    for k in ("csv", "id", "group", "value", "reference", "test"):
        p.add_argument(k)
    a = p.parse_args()
    try:
        _, data = table(a.csv)
        print(
            json.dumps(
                summarize(
                    [(r[a.id], r[a.group], r[a.value]) for r in data],
                    a.reference,
                    a.test,
                ),
                ensure_ascii=False,
            )
        )
    except Exception as e:
        sys.exit(f"STOP: {e}")
