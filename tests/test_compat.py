"""Portable unit and local-integration tests for proteus-agent-skill.

No private paths are hardcoded. Tests that require a local Proteus installation
discover it via Environment.discover() and skip cleanly if unavailable.
"""
from __future__ import annotations

import hashlib
from pathlib import Path
import tempfile
import unittest
from zipfile import ZipFile

from proteus_compat import (
    Environment,
    ProjectAdapter,
    canonical_nets,
    discover_canonical_menus,
    get_pe_file_version,
    make_frameless_wide_canvas,
    resolve_menu,
    set_left_label_offset,
)
from proteus_project import Project, UnsupportedFormat
from proteus_session import parse_sdf


class PureLogicTests(unittest.TestCase):
    def test_menu_resolution_and_ambiguity_rejection(self):
        chinese = {"path": "工具(T)/编译网络表", "enabled": True, "command_id": 59}
        english = {"path": "Tool/Netlist Compiler", "enabled": True, "command_id": 59}
        self.assertEqual(chinese, resolve_menu([chinese], "Tool/Netlist Compiler"))
        with self.assertRaises(ValueError):
            resolve_menu([chinese, english], "Tool/Netlist Compiler")
        with self.assertRaises(ValueError):
            resolve_menu([], "Tool/Netlist Compiler")

    def test_profile_menu_override(self):
        custom = {"path": "Werkzeuge/Netzliste", "enabled": True, "command_id": 999}
        profile = {"menus": {"Tool/Netlist Compiler": {"path": "Werkzeuge/Netzliste", "command_id": 999}}}
        self.assertEqual(custom, resolve_menu([custom], "Tool/Netlist Compiler", profile=profile))

    def test_discover_canonical_menus_keywords(self):
        sample = [
            {"path": "File/Save Project", "enabled": True, "command_id": 1},
            {"path": "File/Save Project As...", "enabled": True, "command_id": 2},
            {"path": "File/Exit Application", "enabled": True, "command_id": 3},
            {"path": "File/Export Graphics/Export Bitmap...", "enabled": True, "command_id": 4},
            {"path": "Tools/Netlist Compiler", "enabled": True, "command_id": 5},
            {"path": "Tools/ASCII Data Import Tool", "enabled": True, "command_id": 6},
            {"path": "System/Set Animation Options...", "enabled": True, "command_id": 7},
            {"path": "Debug/Run Simulation", "enabled": True, "command_id": 8},
            {"path": "Debug/Pause VSM Debugging", "enabled": True, "command_id": 9},
            {"path": "Debug/Stop VSM Debugging", "enabled": True, "command_id": 10},
            {"path": "Debug/1. Simulation Log", "enabled": True, "command_id": 11},
        ]
        mapped, unmatched = discover_canonical_menus(sample)
        self.assertEqual([], unmatched)
        self.assertEqual(11, len(mapped))
        self.assertEqual(1, mapped["File/Save Project"]["command_id"])
        self.assertEqual(2, mapped["File/Save Project As"]["command_id"])

    def test_nonexistent_explicit_install_never_falls_back(self):
        with self.assertRaises(FileNotFoundError):
            Environment.discover(install=r"Z:\definitely-not-a-proteus-install")

    def test_parse_sdf_with_gt_terminal(self):
        sdf = "\n".join(
            [
                "ISIS SCHEMATIC DESCRIPTION FORMAT 8.17",
                "*PARTLIST,2",
                'R1,RESISTOR,330,VALUE=330',
                'D1,LED-RED,LED-RED',
                "*NETLIST,2",
                "#00001,2",
                "R1,PS,2",
                "D1,PS,A",
                "GND,2,CLASS=POWER",
                "D1,PS,K",
                "GND,GT",
            ]
        )
        parsed = parse_sdf(sdf)
        self.assertEqual("330", parsed["parts"]["R1"]["value"])
        self.assertEqual(2, len(parsed["nets"]))
        self.assertEqual([{"name": "GND", "kind": "GT"}], parsed["nets"][1]["terminals"])

    def test_canonical_nets_ignores_order(self):
        a = [[("R1", "2"), ("U1", "PA0")], [("C1", "1"), ("SW1", "1")]]
        b = [[("SW1", "1"), ("C1", "1")], [("U1", "PA0"), ("R1", "2")]]
        self.assertEqual(canonical_nets(a), canonical_nets(b))

    def test_set_left_label_offset(self):
        class _Dummy:
            _terminals = [{"id": "T1", "kind": "label", "name": "ADC_LIGHT"}]

        pos = set_left_label_offset(_Dummy, "T1", "ADC_LIGHT", (0, 254000))
        self.assertLess(pos[0], -5 * 254000)
        self.assertEqual(254000, pos[1])
        self.assertEqual({"position": pos}, _Dummy._terminals[0]["label"])


class LocalProteusIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            cls.env = Environment.discover()
            cls.adapter = ProjectAdapter(cls.env)
        except FileNotFoundError as err:
            raise unittest.SkipTest(f"No single local Proteus installation available: {err}")

    def test_pe_file_version_readable(self):
        ver = get_pe_file_version(self.env.executable)
        self.assertIsNotNone(ver)
        self.assertTrue(ver.startswith("8."), f"Unexpected Proteus version: {ver}")

    def test_real_library_import_and_roundtrip(self):
        source = self.env.template
        before = hashlib.sha256(source.read_bytes()).digest()
        circuit = self.adapter.create()
        circuit.import_device("LED-RED", "ACTIVE").import_device("VSOURCE", "ASIMMDLS")
        circuit.add("LED-RED", "D1", "LED-RED", 5080000, 0)
        circuit.add("VSOURCE", "V1", "5V", 0, 0)
        circuit.add("RESISTOR", "R1", "330", 2540000, 2540000)
        circuit.connect("V1.+", "R1.1").connect("R1.2", "D1.A").connect("D1.K", "V1.-")
        circuit.add_terminal("ground", "", "V1.-", position=(508000, -2540000), rotation=0)
        with tempfile.TemporaryDirectory() as folder:
            path = circuit.save(Path(folder) / "test.pdsprj")
            reopened = self.adapter.open(path)
            self.assertEqual(circuit.nets(), reopened.nets())
            self.assertEqual(circuit.pins("D1"), reopened.pins("D1"))
            self.assertEqual(3, len(Project(path).components()))
            with ZipFile(path) as archive:
                self.assertIsNone(archive.testzip())
            with self.assertRaises(UnsupportedFormat):
                circuit.save(path)
            snapshot = path.read_bytes()
            path.write_bytes(snapshot + b"outside edit")
            with self.assertRaises(UnsupportedFormat):
                reopened.save(path, overwrite=True)
            self.assertEqual(snapshot + b"outside edit", path.read_bytes())

            frameless = Path(folder) / "frameless.pdsprj"
            make_frameless_wide_canvas(path, width_in=22.0, height_in=14.0, out_path=frameless)
            with ZipFile(frameless) as archive:
                self.assertIsNone(archive.testzip())
                dsn = archive.read("ROOT.DSN")
                import struct
                self.assertIn(struct.pack("<ii", 22 * 2540000, 14 * 2540000), dsn)
        self.assertEqual(before, hashlib.sha256(source.read_bytes()).digest())


if __name__ == "__main__":
    unittest.main()
