#!/usr/bin/env python3
"""Write a CycloneDX 1.5 inventory of the desktop application.

Standard library only. Inputs are the lockfiles, ``cargo metadata`` and, for
native code, the Windows WNTR wheel or a built sidecar folder. Anything that
cannot be read from those is left out or marked unknown; nothing is guessed.

    cargo metadata --locked --format-version 1 \\
        --filter-platform x86_64-pc-windows-msvc \\
        --manifest-path desktop/src-tauri/Cargo.toml > cargo.json
    python tools/sbom.py --cargo cargo.json --wheel wntr-*-win_amd64.whl \\
        --out docs/sbom/wds-desktop.cdx.json

Python licences come from the packages installed in the running interpreter,
so run it inside an environment installed from requirements/dev.lock.
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import importlib.metadata
import json
import re
import tomllib
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
NATIVE = (".dll", ".pyd", ".exe")
BUILD_ONLY_ROOT = "pyinstaller"


def licences(text: str | None) -> list:
    return [{"license": {"name": text}}] if text else []


def python_licence(name: str) -> str | None:
    try:
        meta = importlib.metadata.metadata(name)
    except importlib.metadata.PackageNotFoundError:
        return None
    if meta.get("License-Expression"):
        return meta["License-Expression"]
    declared = [c.split(" :: ")[-1] for c in meta.get_all("Classifier", [])
                if c.startswith("License ::") and not c.endswith("OSI Approved")]
    if declared:
        return " AND ".join(declared)
    text = (meta.get("License") or "").strip()
    return text if text and len(text) < 60 and "\n" not in text else None


def component(ref, name, version, **extra) -> dict:
    result = {"type": "library", "bom-ref": ref, "name": name}
    if version:
        result["version"] = version
    result.update({k: v for k, v in extra.items() if v})
    return result


def python_components(lock: Path, project: str):
    """Packages and edges from a ``uv pip compile`` lock and its via notes."""
    packages, parents, current = {}, {}, None
    for line in lock.read_text(encoding="utf-8").splitlines():
        match = re.match(r"^([A-Za-z0-9_.-]+)==([^\s;\\]+)\s*(?:;\s*([^\\]+?))?\s*\\?$", line)
        if match:
            current = f"pkg:pypi/{match[1].lower()}@{match[2]}"
            packages[current] = (match[1].lower(), match[2], match[3])
            parents[current] = []
            continue
        note = re.match(r"^\s+#\s+(?:via\s+)?([A-Za-z0-9_.-]+)(?:\s+\(.*)?$", line)
        if note and current and note[1] != "via":
            parents[current].append(note[1].lower())
    by_name = {}
    for ref, (name, _, _) in packages.items():
        by_name.setdefault(name, []).append(ref)

    edges = {ref: set() for ref in packages}
    edges[project] = set()
    for child, names in parents.items():
        for parent in names:
            if parent == "wds-optimizer":
                edges[project].add(child)
            for ref in by_name.get(parent, []):
                edges[ref].add(child)

    shipped, pending = set(), [project]
    while pending:
        for ref in edges.get(pending.pop(), ()):
            if ref not in shipped and packages[ref][0] != BUILD_ONLY_ROOT:
                shipped.add(ref)
                pending.append(ref)

    components = []
    for ref, (name, version, marker) in packages.items():
        properties = [{"name": "wds:ecosystem", "value": "python"}]
        if marker:
            properties.append({"name": "wds:environment-marker", "value": marker.strip()})
        scope = "required" if ref in shipped else "excluded"
        if name == BUILD_ONLY_ROOT:
            scope = "required"
            properties.append({"name": "wds:note",
                               "value": "Build tool; its bootloader is part of the shipped executable."})
        components.append(component(
            ref, name, version, purl=ref, scope=scope,
            licenses=licences(python_licence(name)), properties=properties))
    return components, edges


def npm_components(lock: Path, project: str):
    packages = json.loads(lock.read_text(encoding="utf-8"))["packages"]
    refs = {}
    for path, data in packages.items():
        if path:
            name = path.split("node_modules/")[-1]
            refs[path] = f"pkg:npm/{name.replace('@', '%40')}@{data['version']}"

    def resolve(parent: str, name: str):
        while True:
            candidate = f"{parent}/node_modules/{name}" if parent else f"node_modules/{name}"
            if candidate in packages:
                return refs[candidate]
            if not parent:
                return None
            parent = parent.rpartition("/node_modules/")[0]

    components, edges, seen = [], {project: set()}, set()
    for path, data in packages.items():
        wanted = {**data.get("dependencies", {}), **data.get("optionalDependencies", {})}
        if not path:
            wanted.update(data.get("devDependencies", {}))
        source = refs.get(path, project)
        edges.setdefault(source, set()).update(
            filter(None, (resolve(path, name) for name in wanted)))
        if not path or source in seen:
            continue
        seen.add(source)
        hashes = []
        algorithm, _, digest = data.get("integrity", "").partition("-")
        if algorithm == "sha512":
            hashes = [{"alg": "SHA-512", "content": base64.b64decode(digest).hex()}]
        components.append(component(
            source, path.split("node_modules/")[-1], data["version"], purl=source,
            scope="excluded" if data.get("dev") else "required", hashes=hashes,
            licenses=licences(data.get("license")),
            properties=[{"name": "wds:ecosystem", "value": "npm"}]))
    return components, edges


def cargo_components(metadata: Path, lock: Path, project: str):
    data = json.loads(metadata.read_text(encoding="utf-8"))
    checksums = {(p["name"], p["version"]): p.get("checksum")
                 for p in tomllib.loads(lock.read_text(encoding="utf-8"))["package"]}
    by_id = {p["id"]: p for p in data["packages"]}
    root = data["resolve"]["root"]
    nodes = {n["id"]: n for n in data["resolve"]["nodes"]}

    def ref(package_id):
        if package_id == root:
            return project
        p = by_id[package_id]
        return f"pkg:cargo/{p['name']}@{p['version']}"

    def linked(package_id):
        for dep in nodes[package_id]["deps"]:
            if any(kind["kind"] is None for kind in dep["dep_kinds"]):
                target = by_id[dep["pkg"]]
                if not any("proc-macro" in t["kind"] for t in target["targets"]):
                    yield dep["pkg"]

    shipped, pending = set(), [root]
    while pending:
        for child in linked(pending.pop()):
            if child not in shipped:
                shipped.add(child)
                pending.append(child)

    components, edges = [], {}
    for package_id, node in nodes.items():
        edges.setdefault(ref(package_id), set()).update(
            ref(d["pkg"]) for d in node["deps"])
        if package_id == root:
            continue
        p = by_id[package_id]
        digest = checksums.get((p["name"], p["version"]))
        components.append(component(
            ref(package_id), p["name"], p["version"], purl=ref(package_id),
            scope="required" if package_id in shipped else "excluded",
            hashes=[{"alg": "SHA-256", "content": digest}] if digest else [],
            licenses=licences(p.get("license")),
            properties=[{"name": "wds:ecosystem", "value": "cargo"}]))
    return components, edges


def native_components(files, origin: str):
    """``files`` yields ``(relative path, bytes)`` of native code."""
    components = []
    for path, content in files:
        digest = hashlib.sha256(content).hexdigest()
        components.append({
            "type": "file",
            "bom-ref": f"file:{path}",
            "name": path,
            "scope": "required",
            "hashes": [{"alg": "SHA-256", "content": digest}],
            "properties": [
                {"name": "wds:ecosystem", "value": "native"},
                {"name": "wds:origin", "value": origin},
                {"name": "wds:version", "value": "unknown"},
                {"name": "wds:licence", "value": "not verified"},
            ],
        })
    return components


def build(args) -> dict:
    project = "pkg:generic/wds-optimizer-desktop"
    version = json.loads((ROOT / "desktop/src-tauri/tauri.conf.json")
                         .read_text(encoding="utf-8"))["version"]
    components, edges = [], {}

    def add(result):
        found, links = result
        components.extend(found)
        for source, targets in links.items():
            edges.setdefault(source, set()).update(targets)

    add(python_components(ROOT / "requirements/desktop.lock", project))
    add(npm_components(ROOT / "desktop/package-lock.json", project))
    if args.cargo:
        add(cargo_components(args.cargo, ROOT / "desktop/src-tauri/Cargo.lock", project))
    native = []
    if args.wheel:
        with zipfile.ZipFile(args.wheel) as wheel:
            native = native_components(
                ((n, wheel.read(n)) for n in sorted(wheel.namelist())
                 if n.lower().endswith(NATIVE)), args.wheel.name)
    if args.bundle:
        native = native_components(
            ((p.relative_to(args.bundle).as_posix(), p.read_bytes())
             for p in sorted(args.bundle.rglob("*"))
             if p.suffix.lower() in NATIVE and p.is_file()), "built sidecar folder")
    components.extend(native)
    edges[project] = edges.get(project, set()) | {c["bom-ref"] for c in native}

    unique = {c["bom-ref"]: c for c in components}
    known = set(unique) | {project}
    return {
        "bomFormat": "CycloneDX",
        "specVersion": "1.5",
        "version": 1,
        "metadata": {"component": {
            "type": "application", "bom-ref": project,
            "name": "WDS Optimizer desktop", "version": version,
            "licenses": licences("MIT")}},
        "components": [unique[key] for key in sorted(unique)],
        "dependencies": [
            {"ref": source, "dependsOn": sorted(edges[source] & known)}
            for source in sorted(edges) if source in known],
    }


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--cargo", type=Path, help="cargo metadata JSON")
    native = parser.add_mutually_exclusive_group()
    native.add_argument("--wheel", type=Path, help="Windows WNTR wheel")
    native.add_argument("--bundle", type=Path, help="built sidecar folder")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    document = build(args)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(document, indent=1, sort_keys=True) + "\n",
                        encoding="utf-8", newline="\n")
    print(f"{len(document['components'])} components written to {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
