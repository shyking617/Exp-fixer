"""Behavioral checks for evidence and sensitivity, independent of official case data."""

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np
from run_local_verification import write_minimal_xlsx

SKILL = Path(os.environ.get("SKILL_UNDER_TEST", Path(__file__).resolve().parents[1] / "skill"))
sys.path.insert(0, str(SKILL / "scripts"))
from curves_engine import profile_curves
from tabular_engine import profile_tabular


class Evidence(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def put(self, name, text):
        path = self.root / name
        path.write_text(text, encoding="utf8")
        return path

    def test_axis_order(self):
        p = self.put("f.csv", "Force_N,Disp_mm\n0,0\n10,1\n20,2\n30,3\n15,4\n")
        q = profile_curves(p)["traces"][0]
        self.assertEqual((q["y_max"], q["peak_line"], q["x_at_ymax"]), (30, 5, 3))
        self.assertAlmostEqual(q["auc_trapz"], 67.5)

    def test_decimal_and_negative_load(self):
        p = self.put("f.csv", "x;y\n0,0;0,0\n1,0;-4,0\n2,0;-8,0\n3,0;-12,0\n4,0;-3,5\n")
        q = profile_curves(p, peak_direction="min", decimal_comma=True, fit_window=[0, 2])["traces"][0]
        self.assertEqual(q["selected_peak"]["line"], 5)
        self.assertAlmostEqual(q["largest_postpeak_step"]["signed_delta"], 8.5)
        self.assertAlmostEqual(q["window_fit"]["slope"], -4)
        self.assertEqual(q["window_fit"]["lines"], [2, 4])
        self.assertEqual(q["window_fit"]["r2"], 1)

    def test_fit_gaps(self):
        p = self.put("f.csv", "x,y\n0,0\n1,4\n2,\n3,12\n4,16\n5,20\n")
        q = profile_curves(p, fit_window=[0, 5])["traces"][0]
        self.assertNotIn("slope", q["window_fit"])

    def test_metadata_tie(self):
        p = self.put("A.csv", "x,y\n0,0\n1,4\n2,8\n3,12\n4,16\n")
        m = self.put("m.csv", "old,new,batch\nA,A,X\n")
        q = profile_curves(p, metadata_path=m)
        self.assertIn("error", q["metadata_link"])
        q = profile_curves(p, metadata_path=m, id_col="new")
        self.assertEqual(q["traces"][0]["metadata"]["source_id"], "A")

    def test_group_comparison(self):
        m = self.put("meta.csv", "id,batch\n" + "".join(f"S{i},{'A' if i < 5 else 'B'}\n" for i in range(8)))
        for i, height in enumerate([9, 10, 10, 11, 30, 29, 30, 31]):
            self.put(f"S{i}.csv", "disp,force\n" + "".join(f"{j},{j * height / 4}\n" for j in range(5)))
        q = profile_curves(self.root, metadata_path=m, id_col="id", group_col="batch")
        t = {x["stem"]: x for x in q["traces"]}
        self.assertEqual(t["S4"]["group_comparison"]["delta"], 20)
        self.assertEqual(t["S6"]["group_comparison"]["delta"], 0)
        self.assertEqual(t["S6"]["group_comparison"]["signed_robust_z"], None)

    def test_wide_headers(self):
        p = self.put(
            "scores.csv", "split,model_A,model_B\n1,.81,.72\n2,.86,.77\n3,.81,.79\n4,.83,.77\n5,.88,.72\n"
        )
        q = profile_tabular(p, mode="splits")["sheets"][0]["splits_analysis"]
        self.assertEqual(q["format"], "wide")
        pair = q["metrics"]["wide_estimators"]["pairwise_comparisons"][0]
        self.assertEqual(pair["wins_a"], 5)
        self.assertAlmostEqual(pair["diff_a_minus_b"]["mean"], (9 + 9 + 2 + 6 + 16) / 500)

    def test_zero_mad(self):
        p = self.put("scores.csv", "split,A,B\n1,0.8,0.7\n2,0.8,0.7\n3,0.8,0.7\n4,0.8,0.7\n5,0.3,1.0\n")
        pair = profile_tabular(p, mode="splits")["sheets"][0]["splits_analysis"]["metrics"][
            "wide_estimators"
        ]["pairwise_comparisons"][0]
        self.assertEqual(pair["zero_mad_deviations"], ["5"])
        self.assertEqual(pair["split_outliers"], [])
        self.assertTrue(pair["leave_one_split_out_sign_flip"])
        np.testing.assert_allclose(pair["leave_one_out_range"], [-0.1, 0.1])

    def test_repeat_weighting(self):
        try:
            from sklearn.dummy import DummyClassifier
        except ImportError:
            self.skipTest("requires scikit-learn")
        from paired_replay import replay

        splits = {"s1": ([3, 4], [0, 1]), "s2": ([3, 4], [0, 1, 2])}
        models = {k: DummyClassifier(strategy="constant", constant=k) for k in (0, 1)}
        run = replay(
            np.arange(5).reshape(-1, 1),
            [0, 0, 1, 0, 1],
            splits,
            models,
            self.root,
            row_ids=list("ABCDE"),
            design="overlapping, unequal holdouts",
        )
        self.assertEqual(run["split_overlap"][0]["shared_test"], 2)
        pair = run["accuracy_pairs"][0]
        self.assertAlmostEqual(pair["equal_object_delta_pp"], 100 / 3)
        self.assertAlmostEqual(pair["pooled_delta_pp"], 60)
        self.assertAlmostEqual(pair["equal_split_delta_pp"], 200 / 3)
        self.assertEqual(pair["matched"][1]["only_b_correct"], ["C"])
        self.assertEqual(pair["matched"][0]["only_a_correct"], ["A", "B"])
        self.assertEqual(pair["n_unique"], 3)
        self.assertEqual(pair["n_test_appearances"], 5)

    def test_group_reversal(self):
        p = self.put(
            "test.csv",
            "id,batch,arm,x\n1,A,T,3\n2,A,T,3\n3,A,T,3\n4,A,C,2\n5,B,T,11\n6,B,C,10\n7,B,C,10\n8,B,C,10\n",
        )
        q = profile_tabular(p, group_cols=["batch", "arm"], value_cols=["x"], contrast=["arm", "T", "C"])
        pooled, a, b = q["sheets"][0]["columns"][3]["contrast"]["comparisons"]
        self.assertEqual(pooled["mean"]["delta"], -3)
        for item in (a, b):
            self.assertEqual(item["mean"]["delta"], 1)
            self.assertTrue(item["mean"]["opposite_to_pooled"])

    def test_effect_influence(self):
        from statistics import mean, median

        p = self.put(
            "case.csv", "sample,arm,value\nX,T,100\nY,T,2\nZ,T,3\nW,T,4\nU,T,>ULOQ\nD,C,9\nE,C,10\nF,C,11\n"
        )
        q = profile_tabular(p, group_cols=["arm"], value_cols=["value"], contrast=["arm", "T", "C"])
        pooled = q["sheets"][0]["columns"][2]["contrast"]["comparisons"][0]
        self.assertEqual(pooled["arms"]["T"]["excluded"], [("C6", "saturated")])
        self.assertEqual(pooled["mean"]["reversal_cells"], ["C2"])
        a, b = [100, 2, 3, 4], [9, 10, 11]
        for agg in [mean, median]:
            effects = [agg(a[:i] + a[i + 1 :]) - agg(b) for i in range(4)] + [
                agg(a) - agg(b[:i] + b[i + 1 :]) for i in range(3)
            ]
            np.testing.assert_allclose(pooled[agg.__name__]["leave_one_range"], [min(effects), max(effects)])

    def test_report_omission(self):
        from range_audit import audit

        d = SKILL / "examples" / "mean_check"
        p = d / "batch.csv"
        q = audit(p, json.loads((d / "plan.json").read_text()))
        a, b = q["checks"]
        self.assertEqual(a["status"], "rounding_compatible")
        self.assertEqual(b["status"], "discrepancy")
        self.assertEqual([item["omitted"] for item in b["single_omission_candidates"]], ["B7"])
        self.assertAlmostEqual(b["computed"], 37.6 / 3)
        self.assertAlmostEqual(b["single_omission_candidates"][0]["mean_without"], 9.2)
        table = profile_tabular(p, value_cols=["signal_mV"])["sheets"][0]
        self.assertEqual(table["edge_case_flags"], [])
        self.assertEqual(table["columns"][-1]["n_missing"], 4)

    def test_iris_crosscheck(self):
        try:
            from sklearn.datasets import load_iris
        except ImportError:
            self.skipTest("requires scikit-learn")
        from paired_replay import replay
        from sklearn.model_selection import StratifiedShuffleSplit
        from sklearn.neighbors import KNeighborsClassifier
        from sklearn.tree import DecisionTreeClassifier

        x, y = load_iris(return_X_y=True)
        splits = dict(
            enumerate(StratifiedShuffleSplit(n_splits=5, test_size=0.2, random_state=37).split(x, y))
        )
        models = {
            "tree": DecisionTreeClassifier(max_depth=2, random_state=37),
            "knn": KNeighborsClassifier(n_neighbors=5),
        }
        result = replay(x, y, splits, models, self.root, design="local repeated holdout, seed 37")
        a = result["accuracy_pairs"][0]
        self.assertEqual(a["n_test_appearances"], 150)
        seen = set()
        score = 0
        for f, (key, (tr, te)) in zip(a["matched"], splits.items()):
            seen.update(te)
            hits = [m.fit(x[tr], y[tr]).predict(x[te]) == y[te] for m in models.values()]
            self.assertEqual(f["only_a_correct"], list(te[hits[0] & ~hits[1]]))
            self.assertEqual(f["only_b_correct"], list(te[hits[1] & ~hits[0]]))
            self.assertEqual(f["both_wrong"], list(te[~hits[1] & ~hits[0]]))
            self.assertEqual(f["both_correct"], sum(hits[0] & hits[1]))
            score += sum(hits[0]) - sum(hits[1])
        self.assertEqual(len(seen), a["n_unique"])
        self.assertAlmostEqual(100 * score / 150, a["pooled_delta_pp"])
        on_disk = json.loads((self.root / "run.json").read_text())
        print(
            "Local Iris",
            {k: v for k, v in on_disk["accuracy_pairs"][0].items() if k not in {"matched", "error_objects"}},
        )

    def test_workbook_checks(self):
        from range_audit import audit

        book = self.root / "test.xlsx"
        write_minimal_xlsx(
            book,
            [
                (
                    "Data",
                    [
                        ["raw", None, "cached"],
                        [10, None, ("=AVERAGE(A2:A4)", 42)],
                        [11],
                        [12],
                        [],
                        ["other"],
                        [">ULOQ"],
                    ],
                    None,
                ),
                ("Report", [["mean"], [11]], None),
            ],
        )

        def job(i, area="A2:A4", **reported):
            return {
                "id": str(i),
                "sheet": "Data",
                "range": area,
                "stat": "mean",
                "unit": "mg/L",
                "reported": {"unit": "mg/L", "decimals": 1, **reported},
            }

        plan = [
            job(1, cell="C2"),
            job(2, sheet="Report", cell="A2"),
            job(3, unit="mg/mL", value=11, source="p1"),
            job(4, "C2:C2", cell="C2"),
            job(5, "A7:A7", cell="C2"),
            job(6, cell="A3"),
            job(7, "A1:B200", cell="A1"),
        ]
        result = audit(book, plan)
        self.assertEqual(len(result["inventory"][0]["blocks"]), 3)
        self.assertEqual(result["counts"], {"rounding_compatible": 1, "discrepancy": 1, "unresolved": 5})
        self.assertEqual(result["checks"][0]["delta"], -31)
        self.assertEqual(result["checks"][0]["reported_cell"]["formula"]["formula"], "=AVERAGE(A2:A4)")
        self.assertIn("formula", result["checks"][3]["blocked"][0])

    def test_rounding_and_sd(self):
        from range_audit import audit

        p = self.put("a.csv", "col\n1\n2\n3\n")

        def cmp(i, stat, v):
            return {
                "id": str(i),
                "sheet": "a",
                "range": "A2:A4",
                "stat": stat,
                "unit": "u",
                "reported": {"value": v, "unit": "u", "source": "synthetic table", "decimals": 2},
            }

        jobs = [cmp(1, "sd_sample", 1), cmp(2, "sd_population", 0.82), cmp(3, "mean", 2.01), cmp(4, "sum", 0)]
        r = audit(p, jobs)
        self.assertEqual(r["counts"], {"rounding_compatible": 2, "discrepancy": 2})
        self.assertIsNone(r["checks"][-1]["relative_delta_pct"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
