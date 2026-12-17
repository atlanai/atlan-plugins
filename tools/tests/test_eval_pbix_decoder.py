"""Direct eval reads of Power BI files, with an optional offline check against Microsoft's public sample."""
from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
import zipfile
from dataclasses import asdict
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
PLUGIN = ROOT / "plugins/atlanai-analytics"
ENGINE = ROOT / "python/analytics-engine/src"
DECODER = PLUGIN / "skills/eval-generation/scripts/pbix_decoder.py"
MODEL = ENGINE / "eval_builder/sources/powerbi/model.py"


class EvalPowerBIReaderTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # Load the same stdlib module the separate decoder runs; the base test environment has no SQLGlot.
        spec = importlib.util.spec_from_file_location("eval_pbix_test_model", MODEL)
        cls.model = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = cls.model
        cls.addClassCleanup(sys.modules.pop, spec.name)
        with mock.patch.object(sys, "path", [str(PLUGIN), *sys.path]):
            spec.loader.exec_module(cls.model)

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.path = self.root / "example.pbix"

    def archive(self, **parts):
        with zipfile.ZipFile(self.path, "w") as z:
            for name, data in parts.items():
                z.writestr(name, data)

    def test_text_schema_takes_precedence_without_starting_a_decoder(self):
        schema = {"model": {"tables": [{"name": "Orders", "measures": [
            {"name": "Orders counted", "expression": "COUNTROWS(Orders)"}]}]}}
        self.archive(DataModelSchema=json.dumps(schema).encode("utf-16"), DataModel=b"unused")
        with mock.patch.object(subprocess, "run", side_effect=AssertionError("unexpected decoder process")):
            model = self.model.from_pbix(self.path)
        self.assertEqual(model.measure("Orders counted"), "COUNTROWS(Orders)")
        self.assertEqual(model.origin, "tmsl")

    def test_live_connection_has_no_model_to_decode(self):
        self.archive(**{"Report/Layout": "{}"})
        with mock.patch.object(subprocess, "run", side_effect=AssertionError("unexpected decoder process")), \
                self.assertRaisesRegex(self.model.ModelUnavailable, "live connection"):
            self.model.from_pbix(self.path)

    def test_missing_decoder_does_not_launch_a_process(self):
        self.archive(DataModel=b"synthetic compressed-model marker")
        with mock.patch.object(self.model.locked_runtime.shutil, "which", return_value=None), \
                mock.patch.object(subprocess, "run", side_effect=AssertionError("unexpected setup or download")):
            self.assertFalse(self.model.pbix_decoder_available())
            with self.assertRaises(self.model.ModelUnavailable) as caught:
                self.model.from_pbix(self.path)
        self.assertIn("uv on PATH", str(caught.exception))

    def test_isolated_decoder_response_restores_model_types_and_values(self):
        self.archive(DataModel=b"binary marker")
        column = self.model.Column("Amount", source_column="amount", summarize_by="sum")
        orders = self.model.Table("Orders", columns={"Amount": column}, measures={"Revenue": "SUM(Orders[Amount])"})
        relationship = self.model.Relationship("Orders", "DateKey", "Date", "Key", active=False)
        expected = self.model.Model(tables={"Orders": orders, "Date": self.model.Table("Date")},
                                    relationships=[relationship], origin="pbix")
        response = subprocess.CompletedProcess([], 0, json.dumps(asdict(expected)), "")
        with mock.patch.object(self.model.locked_runtime.shutil, "which", return_value="/usr/bin/uv"), \
                mock.patch.object(subprocess, "run", return_value=response) as run:
            result = self.model.from_pbix(self.path)
        self.assertEqual(result, expected)
        self.assertEqual(result.measure("revenue"), "SUM(Orders[Amount])")
        command = run.call_args.args[0]
        self.assertIn("--frozen", command)
        self.assertIn("--offline", command)
        self.assertEqual(command[-4:], ["--extra", "pbix", str(DECODER), str(self.path.absolute())])
        self.assertEqual(run.call_args.kwargs["stderr"], subprocess.PIPE)

    def test_binary_model_launches_a_script_accepted_by_the_plugin(self):
        self.archive(DataModel=b"binary marker")
        response = subprocess.CompletedProcess([], 3, b"", b"")
        with mock.patch.object(self.model.locked_runtime.shutil, "which", return_value="/usr/bin/uv"), \
                mock.patch.object(subprocess, "run", return_value=response) as run, \
                self.assertRaisesRegex(self.model.ModelUnavailable, "could not read the embedded model"):
            self.model.from_pbix(self.path)
        script = Path(run.call_args.args[0][-2])
        self.assertTrue(script.is_relative_to(PLUGIN / "skills"))
        self.assertEqual(script.name, "pbix_decoder.py")

    def test_preflight_never_downloads_the_optional_reader(self):
        ready = json.dumps({"python": "3.12.1", "platform": "darwin", "machine": "arm64"})
        for rc, expected in ((0, True), (1, False)):
            result = subprocess.CompletedProcess([], rc, ready if not rc else "", "Network connectivity is disabled")
            with self.subTest(rc=rc), \
                    mock.patch.object(self.model.locked_runtime.shutil, "which", return_value="/usr/bin/uv"), \
                    mock.patch.object(subprocess, "run", return_value=result) as run:
                self.assertIs(self.model.pbix_decoder_available(), expected)
                run.assert_called_once()
                command = run.call_args.args[0]
                self.assertIn("--offline", command)
                self.assertEqual(command[command.index("--extra") + 1], "pbix")
                self.assertEqual(Path(command[-2]).name, "runtime_check.py")
                self.assertEqual(command[-1], "pbix")

    def test_failed_reader_start_does_not_echo_registry_diagnostics(self):
        self.archive(DataModel=b"binary marker")
        response = subprocess.CompletedProcess([], 2, b"", b"private registry detail. Network connectivity is disabled")
        with mock.patch.object(self.model.locked_runtime.shutil, "which", return_value="/usr/bin/uv"), \
                mock.patch.object(subprocess, "run", return_value=response), \
                self.assertRaises(self.model.ModelUnavailable) as caught:
            self.model.from_pbix(self.path)
        self.assertNotIn("private", str(caught.exception))
        self.assertIn("Power BI files (.pbix). Type /analytics-agent:setup,", str(caught.exception))

    def test_incomplete_reader_project_asks_to_refresh_without_launching(self):
        self.archive(DataModel=b"binary marker")
        with mock.patch.object(self.model.locked_runtime, "ROOT", self.root), \
                mock.patch.object(self.model.locked_runtime.shutil, "which", return_value="/usr/bin/uv"), \
                mock.patch.object(subprocess, "run", side_effect=AssertionError("unexpected process")), \
                self.assertRaisesRegex(self.model.ModelUnavailable, "Refresh the plugin"):
            self.model.from_pbix(self.path)

    @unittest.skipUnless(importlib.util.find_spec("sqlglot"), "needs the installed eval engine SQL parser")
    def test_doctor_needs_a_decoder_only_for_an_embedded_binary_model(self):
        with mock.patch.object(sys, "path", [str(ENGINE), str(PLUGIN), *sys.path]):
            from eval_builder import doctor
            from eval_builder.sources.powerbi import model
        for parts, expected in (({"DataModel": b"binary"}, False), ({"DataModelSchema": "{}"}, True),
                                ({"Report/Layout": "{}"}, True)):
            with self.subTest(parts=list(parts)):
                self.archive(**parts)
                with mock.patch.object(model.locked_runtime, "check_ready", return_value="missing wheels") as check:
                    result = doctor.check_powerbi_inputs(self.path)
                self.assertEqual(result.status is doctor.Status.OK, expected)
                if expected:
                    check.assert_not_called()
                else:
                    check.assert_called_once_with(["pbix"])
                    self.assertIn("/analytics-agent:setup and mention your Power BI file", result.fix)
        self.archive(DataModel=b"binary")
        with mock.patch.object(model, "pbix_decoder_available", return_value=True):
            self.assertEqual(doctor.check_powerbi_inputs(self.path).status, doctor.Status.OK)

    @unittest.skipUnless(os.environ.get("ATLAN_TEST_ADVENTUREWORKS_PBIX"),
                         "set ATLAN_TEST_ADVENTUREWORKS_PBIX to Microsoft's AdventureWorks Sales.pbix")
    def test_binary_sample_via_the_locked_decoder_offline(self):
        with mock.patch.dict(os.environ, {"UV_OFFLINE": "1"}):
            self.assertTrue(self.model.pbix_decoder_available())
            model = self.model.from_pbix(Path(os.environ["ATLAN_TEST_ADVENTUREWORKS_PBIX"]))
        self.assertEqual(model.origin, "pbix")
        self.assertIn("USERELATIONSHIP", model.measure("Sales Amount by Due Date"))
        self.assertEqual(model.tables["Sales"].columns["Order Quantity"].summarize_by, "sum")
        relationships = {r.from_column: r.active for r in model.relationships
                         if r.from_table == "Sales" and r.to_table == "Date"}
        self.assertIs(relationships["OrderDateKey"], True)
        self.assertIs(relationships["DueDateKey"], False)


if __name__ == "__main__":
    unittest.main()
