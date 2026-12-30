"""Strict JSON and a local subset of output contracts. No network or modifications."""

import argparse, json, csv, sys
from pathlib import Path
from decimal import Decimal


def need(ok, why):
    if not ok:
        raise ValueError(why)


def unique(items):
    obj = {}
    for k, v in items:
        need(k not in obj, f"Duplicate key {k!r}")
        obj[k] = v
    return obj


def reject(x):
    raise ValueError(f"Nonfinite JSON {x}")


def read(p):
    return json.loads(
        Path(p).read_text(encoding="utf-8-sig"),
        object_pairs_hook=unique,
        parse_float=Decimal,
        parse_constant=reject,
    )


def table(path, sep=",", encoding="utf-8-sig"):
    with open(path, encoding=encoding, newline="") as f:
        reader = csv.reader(f, delimiter=sep, strict=True)
        h = next(reader, [])
        need(
            h and all(k.strip() for k in h) and len(set(h)) == len(h), "Invalid header"
        )
        rows = []
        for i, values in enumerate(reader, 1):
            need(len(values) == len(h), f"Record {i} width mismatch")
            rows.append(dict(zip(h, values)))
        return h, rows


def same(a, b):
    # Python containers treat True as 1. Compare every JSON leaf by type.
    if type(a) is not type(b):
        return {type(a), type(b)} == {Decimal, int} and a == b
    if isinstance(a, dict):
        return a.keys() == b.keys() and all(same(a[k], b[k]) for k in a)
    if isinstance(a, list):
        return len(a) == len(b) and all(same(u, v) for u, v in zip(a, b))
    return a == b


def visit(x, s, path, warn):
    if isinstance(s, list) and all(isinstance(k, str) for k in s):
        s = {"required": s}
    if not isinstance(s, dict):
        warn.add(path + " inspect prose manually")
        return
    known = set(
        "type enum const properties required required_fields items minItems maxItems minLength minimum maximum additionalProperties description title".split()
    )
    if not (s.keys() & (known - {"description", "title"})):
        warn.add(path + " unrecognized contract or field map, use --key")
        return
    for k in s.keys() - known:
        warn.add(path + " unchecked " + k)
    tests = {
        "integer": type(x) == int
        or (type(x) == Decimal and x == x.to_integral_value()),
        "number": type(x) in (Decimal, int),
        "boolean": type(x) == bool,
        "array": type(x) == list,
        "object": type(x) == dict,
        "string": type(x) == str,
        "null": x is None,
    }
    kind = s.get("type")
    if kind is not None:
        kinds = kind if isinstance(kind, list) else [kind]
        if all(k in tests for k in kinds):
            need(any(tests[k] for k in kinds), f"{path}: expected {kind}")
        else:
            warn.add(path + " nonstandard type")
    if "enum" in s:
        need(any(same(x, k) for k in s["enum"]), f"{path} outside enum")
    if "const" in s:
        need(same(x, s["const"]), f"{path} differs from const")
    for k, test in [("minimum", lambda a, b: a >= b), ("maximum", lambda a, b: a <= b)]:
        if k in s and tests["number"]:
            need(test(x, s[k]), path + " " + k)
    if isinstance(x, str):
        need(len(x) >= s.get("minLength", 0), path + " too short")
    if isinstance(x, list):
        need(
            s.get("minItems", 0) <= len(x) <= s.get("maxItems", len(x)),
            path + " item count",
        )
        if "items" in s:
            for j, v in enumerate(x):
                visit(v, s["items"], f"{path}[{j}]", warn)
    if isinstance(x, dict):
        req = s.get("required", s.get("required_fields", []))
        if isinstance(req, list) and all(isinstance(k, str) for k in req):
            need(not set(req) - x.keys(), f"{path} missing {set(req)-x.keys()}")
        else:
            warn.add(path + " inspect required fields manually")
        props = s.get("properties", {})
        extra = x.keys() - props.keys()
        if s.get("additionalProperties") is False:
            need(not extra, f"{path} extra {extra}")
        elif isinstance(s.get("additionalProperties"), dict):
            for k in extra:
                visit(x[k], s["additionalProperties"], path + "." + k, warn)
        for k in x.keys() & props.keys():
            visit(x[k], props[k], path + "." + k, warn)


def check(case, result, files=(), keys=(), csv_rows=()):
    spec = read(case)
    out = read(result)
    warnings = set()
    need(
        isinstance(out, dict)
        and "case_id" in out
        and same(out["case_id"], spec["case_id"]),
        "case_id",
    )
    need(not set(keys) - out.keys(), "Missing explicit keys")
    visit(out, spec.get("output_contract"), "$", warnings)
    root = Path(result).resolve().parent

    def attachment(f):
        need(not Path(f).is_absolute(), "Expected relative output path")
        p = (root / f).resolve()
        need(
            root in p.parents and p.is_file() and p.stat().st_size > 0,
            "File missing/empty/external: " + f,
        )
        return p

    for f in files:
        attachment(f)
    counts = {}
    for f, n in csv_rows:
        with attachment(f).open(encoding="utf-8-sig", newline="") as fp:
            reader = csv.reader(fp, strict=True)
            h = next(reader, [])
            need(
                h and len(set(h)) == len(h) and all(x.strip() for x in h), f + " header"
            )
            size = 0
            for row in reader:
                need(len(row) == len(h), f + " width")
                size += 1
            need(size == int(n), f + " expected " + str(n) + " rows, got " + str(size))
            counts[f] = size
    return dict(
        csv_rows=counts,
        scope="structural subset only",
        review=sorted(warnings),
        files=list(files),
        empty=[k for k, v in out.items() if v in (None, "", [], {})],
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("case")
    p.add_argument("result")
    for opt in ["--file", "--key"]:
        p.add_argument(opt, action="append", default=[])
    p.add_argument(
        "--csv-rows", action="append", nargs=2, default=[], metavar=("PATH", "COUNT")
    )
    p.add_argument(
        "--strict", action="store_true", help="Exit 2 on unchecked contract clauses"
    )
    a = p.parse_args()
    try:
        report = check(a.case, a.result, a.file, a.key, a.csv_rows)
        print(json.dumps(report, ensure_ascii=False))
        if a.strict and report["review"]:
            sys.exit(2)
    except Exception as e:
        sys.exit(f"STOP: {e}")
