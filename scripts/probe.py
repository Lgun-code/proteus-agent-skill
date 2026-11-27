"""Check real Proteus resources, profile state, project editability, and device importability."""
import argparse
import json
from pathlib import Path
import struct
import sys
import xml.etree.ElementTree as ET
from zipfile import BadZipFile, ZipFile


def project_probe(path, adapter):
    path = path.resolve(strict=True)
    if path.suffix.lower() != ".pdsprj":
        raise ValueError(f"Expected a .pdsprj path: {path}")
    with ZipFile(path) as archive:
        members = archive.namelist()
        if len(members) != len(set(members)):
            raise ValueError("Duplicate ZIP member names")
        if not {"PROJECT.XML", "ROOT.DSN", "ROOT.CDB"} <= set(members):
            raise ValueError("Project lacks a required schematic member")
        if archive.getinfo("PROJECT.XML").file_size > 1024 * 1024:
            raise ValueError("PROJECT.XML exceeds the preflight size limit")
        metadata = ET.fromstring(archive.read("PROJECT.XML"))
        version = metadata.find("TIMESTAMP")
        with archive.open("ROOT.CDB") as cdb:
            cdb_version, = struct.unpack("<I", cdb.read(4))
    result = {
        "path": str(path),
        "release": version.get("RELEASE") if version is not None else None,
        "filever": version.get("FILEVER") if version is not None else None,
        "encoding": metadata.get("ENCODING"),
        "cdb_version": cdb_version,
        "members": members,
    }
    try:
        project = adapter.read(path)
        parts = project.components()
    except (ValueError, IndexError, KeyError, struct.error) as error:
        return dict(
            result,
            component_read="rejected",
            offline_edit="unavailable",
            reason=str(error),
            route="use_native_SDF_or_bounded_read_only_decoder",
        )
    result.update(component_read="ok", component_count=len(parts))
    result["program_files"] = [
        {"ref": part["ref"], "program": program, "exists": (path.parent / program).is_file()}
        for part in parts
        if (program := part["properties"].get("PROGRAM"))
    ]
    try:
        adapter.open(path)
    except (ValueError, IndexError, KeyError, struct.error) as error:
        return dict(
            result,
            offline_edit="rejected",
            reason=str(error),
            route="use_native_SDF_or_bounded_read_only_decoder",
        )
    return dict(result, offline_edit="supported_by_current_decoder", route="edit_copy_with_ProjectAdapter_open")


def device_probe(selection, library, adapter, package):
    name, _, source = selection.partition("@")
    result = {"name": name, "library_selector": source or None}
    try:
        definition = library.get(name, source or None)
    except (ValueError, IndexError, struct.error) as error:
        return dict(result, definition="rejected", reason=str(error))
    result.update(
        definition="ok",
        library=definition["library"],
        package=package or definition["package"],
        pin_parse_status=definition["pin_parse_status"],
        pin_count=len(definition["pins"]),
        models=definition["models"],
    )
    try:
        circuit = adapter.create()
        circuit.import_device(definition["name"], definition["library"], package=package)
        circuit.add(definition["name"], "TEST1", definition["name"], 0, 0)
        result["schematic_pins"] = [
            {"name": pin["name"], "number": pin["number"]}
            for pin in circuit.pins("TEST1")
        ]
    except (ValueError, IndexError, KeyError, struct.error) as error:
        result.update(in_memory_placement="rejected", reason=str(error))
    else:
        result["in_memory_placement"] = "ok"
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", type=Path)
    parser.add_argument("--device", action="append", default=[], metavar="NAME[@LIB]")
    parser.add_argument("--package", help="Explicit package when probing exactly one device")
    parser.add_argument("--profile", type=Path, help="Optional proteus-profile.json path")
    args = parser.parse_args()
    if args.package and len(args.device) != 1:
        parser.error("--package requires exactly one --device")
    try:
        import proteus_compat

        profile = proteus_compat.load_profile(args.profile)
        env = proteus_compat.Environment.discover(profile=profile)
        adapter = proteus_compat.ProjectAdapter(env, profile=profile)
        output = {
            "python": sys.executable,
            "adapter": str(Path(proteus_compat.__file__).resolve()),
            "profile": profile.get("_profile_path") if profile else None,
            "proteus_version": env.version,
            "executable": str(env.executable),
            "library": str(env.library),
            "template": str(env.template),
            "native_ui_started": False,
        }
        if args.project:
            output["project"] = project_probe(args.project, adapter)
        if args.device:
            library = adapter.library()
            output["devices"] = [device_probe(device, library, adapter, args.package) for device in args.device]
    except (ImportError, OSError, ValueError, BadZipFile, ET.ParseError, struct.error) as error:
        print(json.dumps({"status": "error", "error": str(error)}, ensure_ascii=False))
        return 2
    print(json.dumps(output, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
