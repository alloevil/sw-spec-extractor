"""Run explicitly with python tests/cad/pinned_recovery.py after populating .cad-cache."""

import io
import os
import sys
import unittest
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from cad.run import ROOT, load_inputs, verify
from sw_spec_extractor import analyze_bytes, extract_bytes


class PinnedRecoveryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cache = Path(os.environ.get("CAD_CACHE", ROOT / ".cad-cache"))
        cls.manifest, _, cls.refs = load_inputs()
        cls.z = zipfile.ZipFile(
            io.BytesIO(verify((cls.cache / "nist-cad.zip").read_bytes(), cls.manifest["archive"]))
        )
        cls.addClassCleanup(cls.z.close)

    def get(self, key):
        ref = self.manifest["cases"][key]
        if "member" in ref:
            data, name = self.z.read(ref["member"]), Path(ref["member"]).name
        else:
            data, name = (self.cache / (key + ".slddrw")).read_bytes(), ref["filename"]
        verify(data, ref)
        return extract_bytes(data, name), analyze_bytes(data, name)

    def test_unchanged_legacy_and_exact_additions_both_required(self):
        from copy import deepcopy
        from unittest.mock import patch

        from cad.run import check_document

        manifest, baseline, refs = load_inputs()
        for k in ("ctc_02", "ftc_11", "ftc_10", "LC9", "LC35"):
            ref = manifest["cases"][k]
            data = (
                self.z.read(ref["member"])
                if "member" in ref
                else (self.cache / (k + ".slddrw")).read_bytes()
            )
            raw, doc = self.get(k)

            def check(key=k, payload=data, filename=raw["file"]):
                return check_document(key, payload, filename, baseline[key], refs.get(key), False)

            self.assertFalse(check()["errors"])
            changes = (
                ["frame"] if k == "ftc_10" else ["delete", "duplicate", "replace", "misattribute", "old"]
            )
            for change in changes:
                mutant = deepcopy(doc)
                if k == "ftc_10":
                    mutant["swift_prefix"][0]["frames"][0]["values"][0]["text"] = "999"
                elif change == "old":
                    mutant["technical_requirements"].insert(0, {"source": "noise", "text": "wrong"})
                elif change == "delete":
                    mutant["technical_requirements"].pop()
                elif change == "duplicate":
                    mutant["technical_requirements"] *= 2
                elif change == "replace":
                    mutant["technical_requirements"][-1]["text"] = "wrong"
                else:
                    mutant["technical_requirements"][-1]["offsets"] = [0]

                def changed(*args, result=mutant, **kwargs):
                    return (
                        analyze_bytes(*args, **kwargs)
                        if kwargs.get("include_recovery") is False
                        else result
                    )

                with patch("cad.run.analyze_bytes", side_effect=changed):
                    self.assertTrue(check()["errors"], (k, change))

    def test_layer_and_source_mutations_cannot_pass_current_analysis(self):
        from unittest.mock import patch

        from cad.run import check_document

        _, baseline, refs = load_inputs()
        for key, field, child, name, value in (
            ("LC9", "projection_layers", None, "mask", 99),
            ("HT18", "sources", "material_records", "offset", -1),
            ("HT33", "sources", "issues", "definition_offset", 0),
        ):
            with self.subTest(key=key):
                raw, doc = self.get(key)
                data = (self.cache / (key + ".slddrw")).read_bytes()
                addition = doc["drawing"][field]
                rows = addition if child is None else addition[child]
                rows[0][name] = value
                legacy = analyze_bytes(data, raw["file"], include_recovery=False)
                self.assertNotIn(field, legacy["drawing"])
                with patch("cad.run.analyze_bytes", side_effect=[legacy, doc]):
                    report = check_document(key, data, raw["file"], baseline[key], refs.get(key), False)
                self.assertTrue(report["errors"])

    def test_general_notes(self):
        for k in ("ctc_02", "ftc_11"):
            with self.subTest(k=k):
                raw, doc = self.get(k)
                ref = self.refs[k]
                originals = [
                    r["text"]
                    for r in raw["feature_strings"]
                    if r["stream"] == ref["stream"] and r["offset"] in ref["offsets"]
                ]
                self.assertEqual(len(originals), 2)
                self.assertEqual(originals[0], originals[1])
                for field in ("notes_3d", "technical_requirements"):
                    self.assertEqual([r["text"] for r in doc[field]].count(originals[0].strip()), 1)
                self.assertEqual(doc["notes_3d"][-1]["offsets"], ref["offsets"])

    def test_pair_provenance(self):
        for k in [x for x in self.refs if x.startswith("LC")] + ["LC35"]:
            with self.subTest(k=k):
                raw, doc = self.get(k)
                pairs = [r for r in doc["technical_requirements"] if r["source"] == "Drawing finish pair"]
                self.assertEqual(len(pairs), 1)
                (pair,) = pairs
                self.assertEqual(pair["sheet_name"], "Sheet1")
                self.assertEqual(pair["text"], "MACHINED SURFACE FINISHES\n125")
                records = {r["offset"]: r for r in raw["display_records"]}
                self.assertEqual(
                    [records[p]["text"].strip() for p in pair["offsets"]], pair["text"].splitlines()
                )

    def test_no_undecoded_tolerance_layouts_in_pinned_parts(self):
        for k, ref in self.manifest["cases"].items():
            if "member" not in ref:
                continue
            with self.subTest(k=k):
                raw, _ = self.get(k)
                (source,) = raw["swift_prefix"]
                self.assertTrue(source["frames"])
                self.assertFalse([f["offset"] for f in source["frames"] if "error" in f])
                if k == "ctc_02":
                    frames = {f["offset"]: f for f in source["frames"]}
                    self.assertEqual(frames[6395]["values"][0]["unequal"]["text"], "0.5")
                    self.assertEqual(frames[24212]["datums"][1]["modifiers"][0]["text"], "<MOD-MMC>")
                if k == "ftc_10":
                    frames = {f["offset"]: f for f in source["frames"]}
                    self.assertEqual(frames[62040]["values"][0]["projected"]["text"], "3.2")
                    datum = frames[86967]["datums"][1]
                    self.assertEqual([v["text"] for v in datum["members"]], ["E", "F", "G"])
                    self.assertEqual([v["text"] for v in datum["modifiers"]], ["<MOD-MMC>"] * 3)

    def test_unbound_frame_must_agree_with_every_display_token(self):
        from copy import deepcopy

        from cad.recovery import check_open_frame

        for case, offset in (("ctc_02", 174831), ("ftc_10", 149526)):
            raw, _ = self.get(case)
            result = {"errors": []}
            check_open_frame(case, raw, self.refs[case], result)
            self.assertFalse(result["errors"])
            self.assertFalse(result["frame_evidence"]["association_verified"])
            for field in ("display", "swift"):
                changed = deepcopy(raw)
                if field == "display":
                    next(r for r in changed["display_records"] if r["offset"] == offset)["text"] = "wrong"
                else:
                    target = "LPROF" if case == "ctc_02" else "FLAT"
                    frames = changed["swift_prefix"][0]["frames"]
                    next(f for f in frames if f["symbol"] == target)["values"][0]["text"] = "wrong"
                report = {"errors": []}
                check_open_frame(case, changed, self.refs[case], report)
                self.assertTrue(report["errors"])

    def test_pre_root_evidence(self):
        for k, code, value, offset, datums, kind, name in (
            ("ctc_02", "LPROF", "0.25", 52576, ["A", "B", "C"], "LineProfile", "Line Profile6"),
            ("ftc_10", "FLAT", "0.2", 11000, ["", "", ""], "Flatness", "Flatness1"),
        ):
            with self.subTest(k=k):
                raw, doc = self.get(k)
                self.assertTrue("swift_prefix" in raw)
                self.assertEqual(raw["swift_prefix"], doc["swift_prefix"])
                (source,) = raw["swift_prefix"]
                (f,) = [f for f in source["frames"] if f["offset"] == offset]
                self.assertEqual((f["symbol"], f["values"][0]["text"]), (code, value))
                self.assertEqual([r["text"] for r in f["datums"]], datums)
                self.assertIn(name, [r["text"] for r in source["diagnostics"]])
                if k == "ctc_02":
                    self.assertTrue(
                        any("Reference Line1 is an invalid" in r["text"] for r in source["diagnostics"])
                    )
                self.assertFalse(any(r["kind"] == kind for r in raw["dimxpert_pmi"][0]["annotations"]))

    def test_ftc09_slot_patterns_keep_each_width_member(self):
        from copy import deepcopy

        from sw_spec_extractor.dimensions import compound_widths

        raw, doc = self.get("ftc_09")
        widths = doc["dimension_evidence"]["compound_widths"]
        self.assertEqual(
            [(w["annotation"], w["feature"], round(w["width"], 3)) for w in widths],
            [("Width17", "Width16", 3.556), ("Width27", "Slot13", 9.525),
             ("Width33", "Slot10", 6.35), ("Width33", "Slot11", 6.35),
             ("Width34", "Width7", 6.35), ("Width34", "Width8", 6.35)],
        )
        self.assertEqual([w.get("pattern_id") for w in widths[-2:]], ["F64064280"] * 2)
        damaged = deepcopy(raw["dimxpert_entities"])
        root = damaged[0]["root"]
        group, = [f for f in root["children"]["Features"] if f["strings"].get("ObjectName") == "Width Pattern1"]
        children = group["children"]["RelatedObjects"][1]["children"]["RelatedObjects"]
        children[1]["refs"]["Features"] = children[0]["refs"]["Features"]
        self.assertEqual(compound_widths(damaged), widths[:-2])

    def test_ftc10_straightness_is_not_flatness(self):
        raw, _ = self.get("ftc_10")
        (prefix,) = raw["swift_prefix"]
        names = {d["offset"]: d["text"] for d in prefix["diagnostics"]}
        self.assertEqual(names[205944], "Flatness1")
        self.assertEqual(names[249289], "Straightness1")
        self.assertIn("invalid feature type for a straightness tolerance", names[249364])
        frames = {f["offset"]: (f["symbol"], f["values"][0]["text"]) for f in prefix["frames"]}
        self.assertEqual(frames[11000], ("FLAT", "0.2"))
        self.assertEqual(frames[88338], ("STRAIGHT", "0.2/15"))

    def test_ftc11_unrounded_width_has_separate_provenance(self):
        _, doc = self.get("ftc_11")
        dims = doc["dimension_evidence"]
        (width,) = dims["compound_widths"]
        self.assertEqual((width["annotation_id"], width["feature_id"]), ("A1733200408", "F1733201176"))
        self.assertAlmostEqual(width["width"], 1.924996912, places=12)
        self.assertLess(width["width"], 1.925)
        (txd,) = [x for x in dims["binary_values"] if x["name"] == "TXD3"]
        self.assertEqual(txd["value_offset"], 23891)
        self.assertAlmostEqual(txd["raw_value"] * 1000, width["width"], places=12)
        d4 = [r for r in dims["binary_values"] if r["name"] == "D4"]
        self.assertEqual(len(d4), 6)
        self.assertEqual([r["value_offset"] for r in d4[-2:]], [58126, 58267])
        self.assertLess(d4[-2]["raw_value"], d4[-1]["raw_value"])
        self.assertEqual(d4[-1]["raw_value"], 0.001925)
        self.assertFalse(any("owner" in x for x in d4))

    def test_ftc11_conflict_is_preserved(self):
        raw, doc = self.get("ftc_11")
        self.assertTrue("dimension_evidence" in doc)
        dims = doc["dimension_evidence"]
        xml = {(r["owner"], r["name"]): r["text"] for r in dims["xml"]}
        self.assertEqual(xml["Annotations", "TXD3"], "1.92")
        self.assertEqual(xml["Sketch1", "D4"], "1.93")
        self.assertEqual(
            [r["text"].strip() for r in dims["display"] if r["offset"] == 53543], ["1.92±0.08"]
        )
        from cad.checks import clause_hashes

        native = doc["notes_3d"][-1]["text"]
        expected = list(enumerate(self.refs["ftc_11"]["clauses"], 1))
        self.assertEqual(native.count("DIRECTLYTOLERANCED"), 1)
        self.assertNotEqual(clause_hashes(native), expected)
        comparison = native.replace("DIRECTLYTOLERANCED", "DIRECTLY-TOLERANCED", 1)
        self.assertEqual(clause_hashes(comparison), expected)
        self.assertTrue(
            any(r["offset"] == 84903 and "DIRECTLYTOLERANCED" in r["text"] for r in raw["display_records"])
        )

    def test_analysis_keeps_all_verified_view_owners(self):
        for case, count in [("LC1", 6), ("LC2", 48), ("CN6", 3)]:
            with self.subTest(case=case):
                raw, doc = self.get(case)
                src = [r for r in raw["display_records"] if r.get("view_trailer_offset")]
                self.assertEqual(len(src), count)
                for field in ("raw_texts", "merged_blocks"):
                    rows = doc["drawing"][field][-count:]
                    self.assertEqual(
                        [(x["text"], x["sheet_name"]) for x in rows],
                        [(r["text"].strip(), r["sheet_name"]) for r in src],
                    )
                    self.assertEqual([x["offset"] for x in rows], [r["offset"] for r in src])

    def test_materials_and_conflicts_are_traceable(self):
        for case in [k for k in self.refs if k.startswith("LC")] + [
            "LC35",
            "HT0",
            "HT20",
        ]:
            with self.subTest(case=case):
                raw, doc = self.get(case)
                (field,) = doc["drawing"]["material_evidence"]
                rows = {r["offset"]: r["text"].strip() for r in raw["display_records"]}
                self.assertEqual([rows[i] for i in field["offsets"]], field["text"].splitlines())
                self.assertEqual(field["conflict"], {"HT0": "grade", "HT20": "temper"}.get(case))
                self.assertEqual(field["sheet_name"], raw["sheet_names"][0])

    def test_display_symbols_survive_analysis_in_source_order(self):
        for case, n in (("CN0", 4), ("CN8", 8), ("LC9", 3), ("HT0", 13)):
            with self.subTest(case=case):
                raw, doc = self.get(case)
                self.assertEqual(len(raw["display_symbols"]), n)
                self.assertEqual(doc["drawing"]["display_symbols"], raw["display_symbols"])

    def test_lc9_no_phantom_sheet(self):
        raw, doc = self.get("LC9")
        self.assertEqual(raw["sheet_names"], ["Sheet1"])
        self.assertEqual(doc["drawing"]["sheet_names"], ["Sheet1"])
        self.assertEqual(
            {x["stream"] for x in doc["images"] if x["stream"].startswith("Images/Sheet_")},
            {"Images/Sheet_0", "Images/Sheet_1"},
        )


if __name__ == "__main__":
    unittest.main()
