"""Run a supplied classification design once and retain row-level evidence. No built-in case choices."""

import csv
import hashlib
import platform
import warnings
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
    log["status"] = "partial" if any("error" in r for r in log["runs"]) else "complete"
    dump_json(log, dest / "run.json")
    return log
