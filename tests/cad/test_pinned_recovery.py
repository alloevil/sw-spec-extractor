"""Run explicitly with python tests/cad/test_pinned_recovery.py after populating .cad-cache."""
import io
import os
import sys
import unittest
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from run import ROOT, load_inputs, verify
from sw_spec_extractor import analyze_bytes, extract_bytes


class PinnedRecoveryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cache = Path(os.environ.get("CAD_CACHE", ROOT / ".cad-cache"))
        cls.manifest, _, cls.refs = load_inputs()
        cls.z = zipfile.ZipFile(io.BytesIO(verify((cls.cache / "nist-cad.zip").read_bytes(), cls.manifest["archive"])))
        cls.addClassCleanup(cls.z.close)

    def get(self, key):
        ref = self.manifest["cases"][key]
        if "member" in ref:
            data, name = self.z.read(ref["member"]), Path(ref["member"]).name
        else:
            data, name = (self.cache / (key+".slddrw")).read_bytes(), ref["filename"]
        verify(data, ref)
        return extract_bytes(data, name), analyze_bytes(data, name)

    def test_general_notes(self):
        for k in ("ctc_02","ftc_11"):
            with self.subTest(k=k):
                raw, doc = self.get(k)
                ref = self.refs[k]
                originals = [r["text"] for r in raw["feature_strings"]
                             if r["stream"] == ref["stream"] and r["offset"] in ref["offsets"]]
                self.assertEqual(len(originals), 2)
                self.assertEqual(originals[0], originals[1])
                for field in ("notes_3d","technical_requirements"):
                    self.assertEqual([r["text"] for r in doc[field]].count(originals[0].strip()),1)
                self.assertEqual(doc["notes_3d"][-1]["offsets"], ref["offsets"])

    def test_pair_provenance(self):
        for k in [x for x in self.refs if x.startswith("LC")]+["LC35"]:
            with self.subTest(k=k):
                raw, doc = self.get(k)
                pairs = [r for r in doc["technical_requirements"] if r["source"]=="Drawing finish pair"]
                self.assertEqual(len(pairs),1)
                pair, = pairs
                self.assertEqual(pair["sheet_name"],"Sheet1")
                self.assertEqual(pair["text"],"MACHINED SURFACE FINISHES\n125")
                records = {r["offset"]:r for r in raw["display_records"]}
                self.assertEqual([records[p]["text"].strip() for p in pair["offsets"]],pair["text"].splitlines())

    def test_pre_root_evidence(self):
        for k, code, value, offset, datums, kind, name in (
                ("ctc_02","LPROF","0.25",52576,["A","B","C"],"LineProfile","Line Profile6"),
                ("ftc_10","FLAT","0.2",11000,["","",""],"Flatness","Flatness1")):
            with self.subTest(k=k):
                raw,doc = self.get(k)
                self.assertIn("swift_prefix",raw)
                self.assertEqual(raw["swift_prefix"],doc["swift_prefix"])
                source, = raw["swift_prefix"]
                f, = [f for f in source["frames"] if f["offset"]==offset]
                self.assertEqual((f["symbol"], f["values"][0]["text"]), (code,value))
                self.assertEqual([r["text"] for r in f["datums"]],datums)
                self.assertIn(name,[r["text"] for r in source["diagnostics"]])
                if k=="ctc_02":
                    self.assertTrue(any("Reference Line1 is an invalid" in r["text"] for r in source["diagnostics"]))
                self.assertFalse(any(r["kind"]==kind for r in raw["dimxpert_pmi"][0]["annotations"]))

    def test_ftc11_conflict_is_preserved(self):
        raw,doc = self.get("ftc_11")
        self.assertIn("dimension_evidence",doc)
        dims=doc["dimension_evidence"]
        xml={(r["owner"],r["name"]):r["text"] for r in dims["xml"]}
        self.assertEqual(xml["Annotations","TXD3"],"1.92")
        self.assertEqual(xml["Sketch1","D4"],"1.93")
        self.assertEqual([r["text"].strip() for r in dims["display"] if r["offset"]==53543],["1.92±0.08"])
        self.assertIn("DIRECTLYTOLERANCED",doc["notes_3d"][-1]["text"])
        self.assertTrue(any(r["offset"]==84903 and "DIRECTLYTOLERANCED" in r["text"] for r in raw["display_records"]))

    def test_lc9_no_phantom_sheet(self):
        raw,doc = self.get("LC9")
        self.assertEqual(raw["sheet_names"],["Sheet1"])
        self.assertEqual(doc["drawing"]["sheet_names"],["Sheet1"])
        self.assertEqual({x["stream"] for x in doc["images"] if x["stream"].startswith("Images/Sheet_")},
                         {"Images/Sheet_0","Images/Sheet_1"})


if __name__=="__main__":
    unittest.main()
