"""Offline setup: discover supported local agents, install wheels once, copy skills."""
import argparse
from datetime import datetime
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import platform
import shutil
import struct
import subprocess
import sys
import sysconfig
import zipfile

ROOT = Path(__file__).resolve().parent
SKILL_NAME = "hwp-review-memo"
RELEASE = "2026.11.04.1"
AGENTS = ("claude", "codex", "dsh", "opencode", "pi", "antigravity")
TARGET_ALIASES = {"agy": "antigravity"}
LABELS = {"claude": "Claude Code", "codex": "Codex", "dsh": "DeepSeek Harness (DSH)",
          "opencode": "OpenCode", "pi": "Pi", "antigravity": "Google Antigravity (agy)",
          "agents": "Shared Agent Skills"}


def profile_dir():
    return Path(os.environ.get("USERPROFILE", str(Path.home()))).absolute()


def config_dir(variable, default):
    value = os.environ.get(variable)
    if not value:
        return default
    path = Path(os.path.expandvars(os.path.expanduser(value)))
    if not path.is_absolute():
        raise ValueError(f"{variable} must be an absolute path: {value}")
    return path


def agent_roots():
    profile = profile_dir()
    xdg = config_dir("XDG_CONFIG_HOME", profile / ".config")
    return {
        "claude": config_dir("CLAUDE_CONFIG_DIR", profile / ".claude"),
        "codex": config_dir("CODEX_HOME", profile / ".codex"),
        "dsh": config_dir("DSH_HOME", profile / ".dsh"),
        "opencode": config_dir("OPENCODE_CONFIG_DIR", xdg / "opencode"),
        "pi": config_dir("PI_CODING_AGENT_DIR", profile / ".pi" / "agent"),
        "antigravity": profile / ".gemini" / "config",
        "agents": profile / ".agents",
    }


def find_command(name):
    """Locate a CLI/shim on PATH without executing it or reading its contents."""
    for suffix in ("", ".exe", ".cmd", ".bat", ".ps1"):
        found = shutil.which(name + suffix)
        if found:
            return found
    return None


def discover_agents(roots):
    variables = {"claude": "CLAUDE_CONFIG_DIR", "codex": "CODEX_HOME", "dsh": "DSH_HOME",
                 "opencode": "OPENCODE_CONFIG_DIR", "pi": "PI_CODING_AGENT_DIR"}
    detected = {}
    for name in AGENTS:
        evidence = []
        directories = [roots[name]]
        commands = (name,)
        if name == "antigravity":
            directories.extend(roots[name].parent / folder for folder in
                               ("antigravity", "antigravity-cli", "antigravity-ide"))
            commands = ("agy", "antigravity")
        for directory in directories:
            if directory.is_dir():
                evidence.append(f"config directory: {directory}")
        variable = variables.get(name)
        if variable and os.environ.get(variable):
            evidence.append(f"environment: {variable}")
        for command_name in commands:
            command = find_command(command_name)
            if command:
                evidence.append(f"CLI: {command}")
        if evidence:
            detected[name] = evidence
    return detected


def install_plan(selected, roots, automatic):
    """Avoid creating a second Codex copy; synchronize existing compatibility copies."""
    plan = {}

    def add(name, root):
        dest = root / "skills" / SKILL_NAME
        key = os.path.normcase(os.path.abspath(dest))
        entry = plan.setdefault(key, {"destination": dest, "owner": root, "agents": []})
        if name not in entry["agents"]:
            entry["agents"].append(name)

    for name in selected:
        if name == "codex" and automatic:
            legacy = roots["codex"] / "skills" / SKILL_NAME
            shared = roots["agents"] / "skills" / SKILL_NAME
            if legacy.exists() or os.environ.get("CODEX_HOME"):
                add(name, roots["codex"])
            if shared.exists() or (not legacy.exists() and not os.environ.get("CODEX_HOME")):
                add(name, roots["agents"])
        else:
            add(name, roots[name])
    # OpenCode/Pi can discover the shared directory too. Update it if already present.
    if set(selected) & {"codex", "opencode", "pi"}:
        if (roots["agents"] / "skills" / SKILL_NAME).exists():
            add("agents", roots["agents"])
    return list(plan.values())


def linked(path):
    return path.is_symlink() or (hasattr(path, "is_junction") and path.is_junction())


def check_destination(dest):
    if linked(dest):
        raise ValueError(f"Skill directory is a link; update its target explicitly: {dest}")
    if dest.exists() and not dest.is_dir():
        raise ValueError(f"Skill destination is not a directory: {dest}")
    if dest.exists():
        for path in dest.rglob("*"):
            if linked(path):
                raise ValueError(f"Existing skill contains a link; left untouched: {path}")


def verify_bundle(root):
    entries = json.loads((root / "SHA256SUMS.json").read_text(encoding="utf-8"))
    for relative, expected in entries.items():
        path = (root / relative).resolve()
        if not path.is_relative_to(root.resolve()) or not path.is_file():
            raise ValueError(f"Missing or invalid bundle path: {relative}")
        if hashlib.sha256(path.read_bytes()).hexdigest() != expected:
            raise ValueError(f"Checksum mismatch: {relative}")
    return len(entries)


def wheel_directory(root):
    if sys.platform != "win32" or platform.machine().lower() not in ("amd64", "x86_64") or struct.calcsize("P") != 8:
        raise ValueError("This bundle requires Windows x64 and 64-bit Python (not ARM64/x86).")
    if sys.implementation.name != "cpython" or sysconfig.get_config_var("Py_GIL_DISABLED"):
        raise ValueError("Use standard CPython, not PyPy or a free-threaded Python build.")
    tag = f"cp{sys.version_info.major}{sys.version_info.minor}"
    folder = root / "wheelhouse" / tag
    if not (folder / "requirements.txt").is_file() or not list(folder.glob("*.whl")):
        raise ValueError(f"No complete wheel set for {tag}. Bundled: Python 3.12 / 3.13 / 3.14 / 3.15.")
    return folder


def runtime_record():
    return {"python_executable": str(Path(sys.executable).absolute()),
            "python_version": platform.python_version(), "release": RELEASE}


def copy_skill(target, destination=None, owner=None):
    roots = agent_roots() if destination is None else None
    owner = owner if owner is not None else roots[target]
    dest = destination if destination is not None else owner / "skills" / SKILL_NAME
    check_destination(dest)
    source = ROOT / SKILL_NAME
    paths = [p for p in source.rglob("*") if p.is_file()
             and "__pycache__" not in p.parts and p.name != "runtime.json"]
    if not (source / "SKILL.md").is_file():
        raise ValueError("Bundled SKILL.md is missing")
    runtime = json.dumps(runtime_record(), indent=2, ensure_ascii=False) + "\n"
    identical = all((dest / p.relative_to(source)).is_file()
                    and p.read_bytes() == (dest / p.relative_to(source)).read_bytes() for p in paths)
    if identical and (dest / "runtime.json").is_file() and (dest / "runtime.json").read_text(encoding="utf-8") == runtime:
        print(f"Already current: {dest}")
        return {"status": "unchanged", "destination": str(dest)}
    backup = None
    if dest.exists():
        backup_dir = owner / "skill-backups"
        backup_dir.mkdir(parents=True, exist_ok=True)
        backup = backup_dir / ("hwp-review-memo-" + datetime.now().strftime("%Y%m%d-%H%M%S-%f") + ".zip")
        with zipfile.ZipFile(backup, "w", zipfile.ZIP_DEFLATED) as z:
            for path in dest.rglob("*"):
                if path.is_file():
                    z.write(path, Path(dest.name) / path.relative_to(dest))
        print(f"Previous skill backed up: {backup}")
    shutil.copytree(source, dest, dirs_exist_ok=True,
                    ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "runtime.json"))
    (dest / "runtime.json").write_text(runtime, encoding="utf-8")
    for path in paths:
        if path.read_bytes() != (dest / path.relative_to(source)).read_bytes():
            raise ValueError(f"Installed file verification failed: {path.name}; backup: {backup}")
    print(f"Skill installed: {dest}")
    return {"status": "installed", "destination": str(dest), "backup": str(backup) if backup else None}


def install_packages(wheels):
    if importlib.util.find_spec("pip") is None:
        subprocess.run([sys.executable, "-m", "ensurepip"], check=True)
    command = [sys.executable, "-m", "pip", "--isolated", "--disable-pip-version-check",
               "--no-input", "install", "--no-index", "--only-binary=:all:",
               "--find-links", str(wheels), "-r", str(wheels / "requirements.txt")]
    if sys.prefix == sys.base_prefix:
        command.append("--user")
    subprocess.run(command, check=True)
    subprocess.run([sys.executable, "-c", "import win32com.client, pythoncom, lxml.etree, PIL.Image; print('Dependency imports OK; HWP was not opened.')"], check=True)


def main():
    ap = argparse.ArgumentParser(description="Offline HWP skill setup for detected local agents (default: auto)")
    ap.add_argument("--target", action="append", choices=(*AGENTS, *TARGET_ALIASES, "agents"),
                    help="Install only to a named target (repeatable); default: detect all supported agents")
    ap.add_argument("--packages-only", action="store_true", help="Install Python packages without copying skills")
    ap.add_argument("--list-agents", action="store_true", help="Show detection and paths; change nothing")
    ap.add_argument("--dry-run", "--check-only", dest="dry_run", action="store_true",
                    help="Verify bundle/platform and show the installation plan; change nothing")
    args = ap.parse_args()
    if args.packages_only and args.target:
        ap.error("--packages-only cannot be combined with --target")
    roots = agent_roots()
    detected = discover_agents(roots)
    for name in AGENTS:
        state = "; ".join(detected[name]) if name in detected else "not detected"
        print(f"{LABELS[name]}: {state}")
    selected = [] if args.packages_only else list(dict.fromkeys(
        TARGET_ALIASES.get(name, name) for name in (args.target or detected)))
    plan = install_plan(selected, roots, automatic=args.target is None)
    print("\nInstallation destinations:")
    for entry in plan:
        print(f"  {', '.join(entry['agents'])}: {entry['destination']}")
    if args.list_agents:
        return 0
    if not selected and not args.packages_only:
        print("No supported agent detected. Use --target NAME to choose a location, or --packages-only.")
        return 2
    count = verify_bundle(ROOT)
    wheels = wheel_directory(ROOT)
    print(f"Verified {count} files. Python: {sys.executable}; wheels: {wheels.name}", flush=True)
    if args.dry_run:
        for entry in plan:
            check_destination(entry["destination"])
        print("Dry run: packages and skills were not changed.")
        return 0
    install_packages(wheels)
    results = []
    for entry in plan:
        try:
            result = copy_skill(entry["agents"][0], entry["destination"], entry["owner"])
        except (OSError, ValueError) as exc:
            result = {"status": "failed", "destination": str(entry["destination"]), "error": str(exc)}
            print(f"FAILED: {entry['destination']}: {exc}")
        results.append(result)
    failed = sum(r["status"] == "failed" for r in results)
    print(f"\nResult: {len(results) - failed} destinations ready; {failed} failed.")
    print(f"Python packages installed for: {sys.executable}")
    print("Each installed skill records this interpreter in runtime.json. Reload/restart agents if needed.")
    return 2 if failed else 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        raise SystemExit(f"Installation stopped: {exc}")
