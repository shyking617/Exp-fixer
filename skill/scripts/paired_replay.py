"""Run a supplied classification design once and retain row-level evidence. No built-in case choices."""

import csv
import hashlib
import platform
import warnings
from itertools import combinations
from pathlib import Path

import numpy as np
import sklearn
from io_utils import dump_json
from sklearn.base import clone
from sklearn.metrics import accuracy_score, confusion_matrix


def _take(x, ix):
    return x.iloc[ix] if hasattr(x, "iloc") else np.asarray(x)[ix]


def _indices(seq, n):
    v = np.asarray(seq)
    if v.ndim != 1 or not v.size or v.dtype.kind not in "iu":
        raise ValueError("Supply nonempty 1-D integer positional indices")
    if v.min() < 0 or v.max() >= n or len(np.unique(v)) != len(v):
        raise ValueError("Invalid or repeated positions within one partition")
    return v.astype(int)


def replay(X, y, splits, models, out, *, metrics=None, row_ids=None, design):
    """splits maps original split IDs to (train, test). metrics map names to f(true,pred)."""
    n = len(y)
    labels = np.unique(y)
    y = np.asarray(y)
    ids = list(range(n)) if row_ids is None else list(row_ids)
    metrics = {"accuracy": accuracy_score} if metrics is None else metrics
    if y.ndim != 1 or len(X) != n or len(ids) != n or len(set(map(str, ids))) != n:
        raise ValueError("Check X, 1D target and unique source row IDs")
    if set(metrics) & {"estimator", "split"}:
        raise ValueError("Metric name conflicts with a key column")
    if not design or not splits or not models or not metrics:
        raise ValueError("Supply source/design, splits, estimators and metrics")
    for keys in [splits, models, metrics]:
        if len(set(map(str, keys))) != len(keys) or not all(str(k).strip() for k in keys):
            raise ValueError("Missing or ambiguous names")
    dest = Path(out)
    dest.mkdir(parents=True, exist_ok=True)
    log = dict(
        design=design,
        python=platform.python_version(),
        numpy=np.__version__,
        sklearn=sklearn.__version__,
        label_order=labels,
        row_ids=ids,
        positions="zero-based",
        n=n,
        splits=[],
        runs=[],
        status="partial",
        estimators={
            str(k): dict(class_name=type(v).__name__, params=v.get_params(deep=True))
            for k, v in models.items()
        },
    )
    coverage = np.zeros(n, dtype=int)
    partitions = []
    for name, (train, test) in splits.items():
        tr, te = _indices(train, n), _indices(test, n)
        if np.intersect1d(tr, te).size:
            raise ValueError(f"train/test overlap in {name}")
        coverage[te] += 1

        def counts(ix):
            return [int(np.sum(y[ix] == c)) for c in labels]

        digest = hashlib.sha256((str(tr.tolist()) + "|" + str(te.tolist())).encode()).hexdigest()
        log["splits"].append(
            dict(
                split=name,
                train=tr,
                test=te,
                train_class_n=counts(tr),
                test_class_n=counts(te),
                ordered_sha256=digest,
            )
        )
        partitions.append((name, tr, te))
    log["split_overlap"] = [
        dict(
            splits=[a, b],
            shared_train=int(np.intersect1d(tr_a, tr_b).size),
            shared_test=int(np.intersect1d(te_a, te_b).size),
            same_test_set=bool(np.array_equal(np.sort(te_a), np.sort(te_b))),
        )
        for (a, tr_a, te_a), (b, tr_b, te_b) in combinations(partitions, 2)
    ]
    log["test_appearances_by_position"] = coverage
    log["unique_test_rows"] = int(np.count_nonzero(coverage))
    dump_json(log, dest / "run.json")
    with (dest / "scores.csv").open("w", encoding="utf-8", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["split", "estimator", *metrics])
        for name, tr, te in partitions:
            for key, estimator in models.items():
                run = dict(split=name, estimator=key)
                log["runs"].append(run)
                values = {}
                with warnings.catch_warnings(record=True) as caught:
                    warnings.simplefilter("always")
                    try:
                        fitted = clone(estimator).fit(_take(X, tr), y[tr])
                        pred = np.asarray(fitted.predict(_take(X, te)))
                        if pred.shape != y[te].shape or not np.isin(pred, labels).all():
                            raise ValueError("Unexpected prediction shape or class")
                        run.update(
                            truth=y[te],
                            pred=pred,
                            wrong_positions=te[pred != y[te]],
                            confusion_true_by_pred=confusion_matrix(y[te], pred, labels=labels),
                        )
                        for metric, fn in metrics.items():
                            value = float(fn(y[te], pred))
                            if not np.isfinite(value):
                                raise ValueError(f"Non-finite {metric}")
                            values[metric] = value
                        run["metrics"] = values
                    except Exception as exc:
                        run["error"] = f"{type(exc).__name__}: {exc}"
                        values = {}
                run["warnings"] = [str(w.message) for w in caught]
                writer.writerow([name, key, *[values.get(k, "") for k in metrics]])
                f.flush()
                dump_json(log, dest / "run.json")
    log["accuracy_pairs"] = _compare(log, partitions, models, ids, y, coverage)
    log["status"] = "partial" if any("error" in r for r in log["runs"]) else "complete"
    dump_json(log, dest / "run.json")
    return log


def _compare(log, partitions, models, ids, y, coverage):
    """Descriptive decomposition, conditional on splits with both runs successful."""
    lookup = {(r["split"], r["estimator"]): r for r in log["runs"]}
    pairs = []
    for a, b in combinations(models, 2):
        folds = []
        excluded = []
        balance = np.zeros(len(ids), dtype=int)
        seen = np.zeros_like(balance)
        mistakes = np.zeros_like(balance)
        for split, _, test in partitions:
            ra, rb = lookup[split, a], lookup[split, b]
            if "error" in ra or "error" in rb:
                excluded.append(split)
                continue
            truth = y[test]
            right_a = ra["pred"] == truth
            right_b = rb["pred"] == truth
            net = right_a.astype(int) - right_b.astype(int)
            balance[test] += net
            seen[test] += 1
            mistakes[test] += ~(right_a & right_b)

            def refs(mask):
                return [ids[i] for i in test[mask]]

            folds.append(
                dict(
                    split=split,
                    n=len(test),
                    resolution_pp=100 / len(test),
                    both_correct=int((right_a & right_b).sum()),
                    only_a_correct=refs(net > 0),
                    only_b_correct=refs(net < 0),
                    both_wrong=refs(~(right_a | right_b)),
                    net_correct_a_minus_b=int(net.sum()),
                    delta_pp=100 * net.mean(),
                    by_class=[
                        dict(label=c, n=int((truth == c).sum()), net_correct=int(net[truth == c].sum()))
                        for c in log["label_order"]
                    ],
                )
            )
        result = dict(estimators=[a, b], matched=folds, excluded_splits=excluded)
        if folds:
            matched = seen > 0
            result.update(
                n_test_appearances=int(seen.sum()),
                n_unique=int(matched.sum()),
                equal_split_delta_pp=float(np.mean([f["delta_pp"] for f in folds])),
                pooled_delta_pp=100 * float(balance.sum()) / seen.sum(),
                equal_object_delta_pp=100 * float(np.mean(balance[matched] / seen[matched])),
                error_objects=[
                    dict(
                        row_id=ids[i],
                        matched_appearances=int(seen[i]),
                        total_test_appearances=int(coverage[i]),
                        at_least_one_wrong=int(mistakes[i]),
                        net_correct=int(balance[i]),
                    )
                    for i in np.flatnonzero(mistakes)
                ],
            )
        pairs.append(result)
    return pairs
