#!/usr/bin/env python3
"""Verify portable reference metadata transformations and their XML boundary."""

import importlib.util
import io
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from zipfile import ZipFile

import pyarrow as pa

from catalog import CATALOG

HERE = Path(__file__).resolve().parent
publisher_spec = importlib.util.spec_from_file_location("portable_publisher", HERE / "publish.py")
publisher = importlib.util.module_from_spec(publisher_spec)
publisher_spec.loader.exec_module(publisher)

SDK = HERE.parents[3] / "xstream-operator-sdk/python"
NAMES = ("medline_data", "bio_project_data", "bio_sample", "go_data", "gene", "ensembl", "interpro_data",
         "pathway", "pdb_data", "pfam_data")


class ReferenceDataTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.checkout = Path(sys.argv[1])
        cls.runtime = {"name": "python-arrow", "version": "2.0", "image": "sample", "archive": {}}

    def run_artifact(self, name, input_bytes):
        spec = CATALOG[name]
        manifest, source, _license, _inputs, _evidence = publisher.prepare(name, spec, self.runtime, self.checkout)
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            with ZipFile(io.BytesIO(source)) as archive:
                for item in archive.namelist():
                    if item.startswith("src/"):
                        archive.extract(item, root)
            chunks = pa.table({"data": pa.array([input_bytes[i:i+7] for i in range(0, len(input_bytes), 7)],
                                               type=pa.binary())})
            with (root/"source.arrow").open("wb") as stream:
                with pa.ipc.new_stream(stream, chunks.schema) as writer:
                    writer.write_table(chunks, max_chunksize=2)
            (root/"manifest.json").write_text(
                '[{"port":"source","file":"source.arrow","representation":"bytes","format":"bytes"}]'
            )
            (root/"params.json").write_text("{}")
            entry = manifest["execution"]["entrypoint"]
            launch = (
                "import runpy,sys;"
                f"sys.path[:0]=[{str(root/'src')!r},{str(SDK)!r}];"
                f"runpy.run_module({entry!r},run_name='__main__')"
            )
            return subprocess.run([sys.executable, "-c", launch, "operator", str(root), str(root/"params.json")],
                                  capture_output=True, timeout=20)

    def test_catalog_fixtures(self):
        for name in NAMES:
            with self.subTest(operator=name):
                result = self.run_artifact(name, CATALOG[name]["fixture"])
                self.assertEqual(result.returncode, 0, result.stderr.decode())
                self.assertEqual(publisher.parse_frames(result.stdout, {"result": "records"})["result"], CATALOG[name]["expected"])

    def test_empty_documents_keep_output_contract(self):
        for name in NAMES:
            with self.subTest(operator=name):
                result = self.run_artifact(name, b"")
                self.assertEqual(result.returncode, 0, result.stderr.decode())
                self.assertEqual(publisher.parse_frames(result.stdout, {"result": "records"})["result"], [])

    def test_internal_xml_declaration_is_rejected(self):
        result = self.run_artifact("medline_data", b"<!DOCTYPE PubmedArticleSet []><PubmedArticleSet/>")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(b"XML document types are unsupported", result.stderr)

    def test_multiple_obo_stanzas_and_final_line(self):
        data = b"format-version: 1.2\r\n\r\n[Term]\r\nid: GO:0000002\r\n[Typedef]\r\nid: part_of"
        result = self.run_artifact("go_data", data)
        self.assertEqual(result.returncode, 0, result.stderr.decode())
        rows = publisher.parse_frames(result.stdout, {"result": "records"})["result"]
        self.assertEqual([(row["stanza_name"], row["id"]) for row in rows],
                         [("Term", "GO:0000002"), ("Typedef", "part_of")])

    def test_rejects_malformed_records(self):
        cases = {
            "gene": (b"1\t2\tA\n", b"15 or 16 tab-separated fields"),
            "ensembl": (b"chr1\tx\tgene\t0\t2\t.\t+\t.\tID=x\n", b"invalid coordinates"),
            "interpro_data": (b"<!DOCTYPE interprodb []><interprodb/>", b"XML document types are unsupported"),
            "pathway": (b"ENTRY       map00001", b"missing its /// terminator"),
            "pdb_data": (b"TITLE     Missing PDB header\n", b"Expected one fixed-width PDB HEADER"),
            "pfam_data": (b"# STOCKHOLM 1.0\n#=GF ID Example\n", b"missing its // terminator"),
        }
        for name, (data, message) in cases.items():
            with self.subTest(operator=name):
                result = self.run_artifact(name, data)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(message, result.stderr)


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("Usage: test_reference_data.py PIFLOW_CHECKOUT")
    unittest.main(argv=sys.argv[:1])
