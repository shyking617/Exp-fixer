"""Independent recomputations and failure regressions. PYTHONPATH may supply optional sklearn."""

import csv
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
S = Path(os.environ.get("SKILL_UNDER_TEST", ROOT / "skill"))
sys.path.insert(0, str(S / "scripts"))
from curves_engine import profile_curves
from reconcile_audit import check_deliverables, reconcile_sources
from tabular_engine import profile_tabular


class AuditTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name)

    def put(self, name, txt):
        f = self.path / name
        f.write_text(txt, encoding="utf8")
        return f

    def test_first_pair_and_direction(self):
        p = self.put("f.csv", "split,model,error\n1,A,2\n1,B,3\n2,A,1\n2,B,1\n3,A,0\n3,B,2\n")
        r = profile_tabular(p, mode="splits")["sheets"][0]
        self.assertEqual(r["n_data_rows"], 6)
        q = profile_tabular(p, mode="splits", lower_is_better=["error"])["sheets"][0]["splits_analysis"][
            "metrics"
        ]["error"]["pairwise_comparisons"][0]
        self.assertEqual((q["wins_a"], q["ties"], q["wins_b"]), (2, 1, 0))
        self.assertEqual(q["per_split_deltas"][0]["cell_a"], "C2")

    def test_duplicate_match(self):
        p = self.put("f.csv", "fold,Tree,LR\n1,1,3\n2,2,4\n2,5,3\n3,3,4\n")
        r = profile_tabular(p, mode="splits")["sheets"][0]["splits_analysis"]["metrics"]["wide_estimators"]
        self.assertEqual(r["pairwise_comparisons"][0]["n_matched_splits"], 2)

    def test_separate_families(self):
        p = self.put("f.csv", "id,value\ns1,0\ns2,1\ns3,2\ns4,3\ns5,4\ns6,5\ns7,6\ns8,7\ns9,8\ns10,100\n")
        custom = json.loads((S / "references/thresholds.json").read_text())
        custom["tabular"].update(tukey_iqr_soft=250, tukey_iqr_extreme=500, classic_z_threshold=20)
        r = profile_tabular(p, thresholds_path=self.put("t.json", json.dumps(custom)))["sheets"][0][
            "anomalies"
        ]
        self.assertEqual(r[0]["consensus_level"], "threshold_sensitive")

    def test_acquisition_order(self):
        p = self.put("a.csv", "x,y\n0,0\n1,1\n2,2\n1,0\n0,0\n")
        r = profile_curves(p)
        self.assertEqual(r["n_invalid_traces"], 1)
        self.assertAlmostEqual(r["traces"][0]["signed_area_observed_segments"], 1.0)

    def test_missing_middle_column(self):
        p = self.put("a.csv", "Time,Disp,Force,Other\n0,0,0,0\n1,1,1,0\n2,,2,99\n3,3,3,0\n4,4,4,0\n5,5,5,0\n")
        r = profile_curves(p)["traces"][0]
        self.assertEqual((r["invalid_lines"], r["peak_line"]), ([4], 7))
        self.assertAlmostEqual(r["auc_trapz"], 8.5)

    def test_id_integrity(self):
        left = self.put("a.csv", "id,v\nX.1,1\nX.2,2\nY,3\nY,9\n")
        right = self.put("b.csv", "id,v\nX.1,1\nX.2,2\nY,9\n")
        x = reconcile_sources(left, right, "id", "id", "v", "v")
        self.assertEqual(x["numeric_summary"]["n_match"], 2)
        self.assertEqual(x["id_reconciliation"]["duplicates_left"], ["Y"])

    def test_unresolved_identity(self):
        d = self.path / "traces"
        d.mkdir()
        for name in ("x-1", "x_1"):
            self.put(f"traces/{name}.csv", "x,y\n0,0\n1,1\n2,2\n3,3\n4,4\n")
        meta = self.put("info.csv", "id,batch\nx1,lot1\n")
        self.assertEqual(profile_curves(d, metadata_path=meta)["metadata_link"]["n_matched"], 0)

    def test_strict_json(self):
        self.put("result.json", '{"case_id":"x","sources":["p"],"uncertainty":["u"],"x":NaN}')
        self.assertEqual(check_deliverables(self.path)["overall_status"], "FAIL")

    def test_nested_schema(self):
        c = self.put(
            "case.json",
            json.dumps(
                dict(
                    case_id="x",
                    output_contract={
                        "properties": {
                            "arr": {"type": "array", "items": {"type": "object", "required": ["unit"]}}
                        }
                    },
                )
            ),
        )
        self.put("result.json", '{"case_id":"x","sources":["p"],"uncertainty":["u"],"arr":[{}]}')
        self.assertEqual(check_deliverables(self.path, c)["overall_status"], "FAIL")

    def test_example_truth(self):
        d = S / "examples/minimal_example"
        expected = json.loads((d / "sample_result_example.json").read_text())
        with open(d / "sample_assay.csv") as f:
            rows = list(csv.DictReader(f))
        vals = [float(r["concentration_mg_L"]) for r in rows if r["concentration_mg_L"] not in ("", ">ULOQ")]
        self.assertAlmostEqual(np.subtract(*np.percentile(vals, [75, 25])), expected["trends"]["iqr_mg_L"])
        self.assertAlmostEqual(
            (max(vals) - np.mean(vals)) / np.std(vals, ddof=1),
            expected["anomalies"][0]["classic_z"],
            places=4,
        )
        actual = profile_tabular(d / "sample_assay.csv", group_cols=["batch", "group"])["sheets"][0][
            "anomalies"
        ]
        self.assertEqual(actual[0]["methods_triggered"], expected["anomalies"][0]["methods_triggered"])

    def test_empty_joint_group(self):
        p = self.put(
            "cells.csv", "id,batch,group,signal\n1,A,T,>ULOQ\n2,A,T,\n3,A,C,10\n4,B,C,20\n5,B,T,22\n"
        )
        c = profile_tabular(p, group_cols=["batch", "group"], value_cols=["signal"])["sheets"][0]["columns"][
            -1
        ]
        g = c["joint_groups"][0]
        self.assertEqual(g["n_rows"], 2)
        self.assertEqual(g["stats"]["n"], 0)
        self.assertEqual(g["counts"], {"saturated": 1, "missing": 1})

    def test_mixed_axes(self):
        for i, u in enumerate(["N", "N", "kN"]):
            self.put(f"{i}.csv", f"disp,force_{u}\n0,0\n1,1\n2,2\n3,3\n4,4\n")
        r = profile_curves(self.path)
        self.assertIn("skipped", r["envelope_summary"])
        self.assertFalse(r["cohort_feature_summary"])

    def test_openpyxl(self):
        try:
            import openpyxl
        except ImportError:
            self.skipTest("optional reader")
        w = openpyxl.Workbook()
        w.active.append(["id", "v", "double"])
        for j in range(1, 6):
            w.active.append([f"S{j}", j, f"=B{j + 1}*2"])
        w.save(self.path / "f.xlsx")
        report = profile_tabular(self.path / "f.xlsx")
        self.assertEqual(report["backend"], "openpyxl")
        self.assertEqual(report["sheets"][0]["uncached_formulas"], ["C2", "C3", "C4", "C5", "C6"])

    def test_iris(self):
        try:
            from sklearn.datasets import load_iris
        except ImportError:
            self.skipTest("scikit-learn optional")
        from paired_replay import replay
        from sklearn.dummy import DummyClassifier
        from sklearn.model_selection import StratifiedKFold
        from sklearn.tree import DecisionTreeClassifier

        x, y = load_iris(return_X_y=True)
        splits = dict(enumerate(StratifiedKFold(5, shuffle=True, random_state=17).split(x, y)))
        models = {
            "A": DecisionTreeClassifier(max_depth=2, random_state=17),
            "B": DummyClassifier(strategy="most_frequent"),
        }
        r = replay(
            x, y, splits, models, self.path, design="local validation only, load_iris + stratified seed 17"
        )
        self.assertEqual(r["status"], "complete")
        self.assertTrue(np.all(r["test_appearances_by_position"] == 1))
        self.assertEqual(len(r["runs"]), 10)
        for run in r["runs"]:
            i = run["split"]
            predicted = run["pred"]
            self.assertEqual(run["metrics"]["accuracy"], np.mean(y[splits[i][1]] == predicted))
            self.assertEqual(run["confusion_true_by_pred"].sum(), 30)
            np.testing.assert_array_equal(run["wrong_positions"], splits[i][1][y[splits[i][1]] != predicted])
        pairs = profile_tabular(self.path / "scores.csv", mode="splits")["sheets"][0]["splits_analysis"][
            "metrics"
        ]["accuracy"]
        self.assertEqual(pairs["pairwise_comparisons"][0]["n_matched_splits"], 5)
        with self.assertRaises(ValueError):
            replay(x, y, {0: ([0, 1], [1, 2])}, models, self.path, design="invalid overlap")


if __name__ == "__main__":
    unittest.main(verbosity=2)
