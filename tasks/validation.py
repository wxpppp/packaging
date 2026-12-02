from __future__ import annotations

import argparse
import ctypes
import hashlib
import importlib.metadata
import json
import platform
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import packaging
from packaging import tags


def prepare(directory: Path) -> None:
    directory = directory.resolve()
    wheels = directory / "wheels"
    assert all(path.name.endswith("-none-any.whl") for path in wheels.glob("*.whl"))
    pip_wheel = next(wheels.glob("pip-*.whl"))
    packaging_wheel = next(wheels.glob("packaging-*.whl"))
    with tempfile.TemporaryDirectory() as temporary:
        unpacked = Path(temporary)
        for wheel in [pip_wheel, packaging_wheel]:
            subprocess.run(
                [sys.executable, "-m", "wheel", "unpack", str(wheel), "-d", temporary],
                check=True,
            )
        pip_directory = next(unpacked.glob("pip-*"))
        packaging_directory = next(unpacked.glob("packaging-*"))
        source = packaging_directory / "packaging"
        vendored = pip_directory / "pip/_vendor/packaging"
        shutil.rmtree(vendored)
        shutil.copytree(source, vendored)
        licenses = next(packaging_directory.glob("*.dist-info")) / "licenses"
        if licenses.is_dir():
            shutil.copytree(licenses, vendored, dirs_exist_ok=True)
        expected = {
            str(path.relative_to(source)): hashlib.sha256(path.read_bytes()).hexdigest()
            for path in source.rglob("*.py")
        }
        (directory / "packaging-files.json").write_text(json.dumps(expected, indent=2))
        pip_wheel.unlink()
        subprocess.run(
            [
                sys.executable,
                "-m",
                "wheel",
                "pack",
                str(pip_directory),
                "--build-number",
                "1",
                "--dest-dir",
                str(wheels),
            ],
            check=True,
        )


def verify(policy: str) -> None:
    pip_tags = importlib.import_module("pip._vendor.packaging.tags")
    pip_utils = importlib.import_module("pip._vendor.packaging.utils")
    vendored_packaging = importlib.import_module("pip._vendor.packaging")
    vendored_file = vendored_packaging.__file__
    assert vendored_file is not None
    expected = json.loads(
        Path("/src/validation-bundle/packaging-files.json").read_text(),
    )
    for directory in [Path(packaging.__file__).parent, Path(vendored_file).parent]:
        for name, digest in expected.items():
            assert hashlib.sha256((directory / name).read_bytes()).hexdigest() == digest
    getauxval = ctypes.CDLL(None).getauxval
    getauxval.argtypes = [ctypes.c_ulong]
    getauxval.restype = ctypes.c_ulong
    hwcap = getauxval(16)
    runtime = {
        "machine": platform.machine(),
        "hwcap": hex(hwcap),
        "lsx": bool(hwcap & (1 << 4)),
        "lasx": bool(hwcap & (1 << 5)),
    }
    print(json.dumps(runtime, indent=2), flush=True)
    assert runtime["lsx"]
    platforms = list(tags.platform_tags())
    assert policy in platforms, platforms
    assert list(pip_tags.platform_tags()) == platforms
    wheels = list(Path("wheelhouse").glob("*.whl"))
    assert len(wheels) == 1, wheels
    wheel = wheels[0]
    wheel_tags = pip_utils.parse_wheel_filename(wheel.name)[3]
    assert policy in {tag.platform for tag in wheel_tags}
    assert wheel_tags & set(pip_tags.sys_tags())
    subprocess.run(
        [sys.executable, "-m", "pip", "install", "--no-index", str(wheel)],
        check=True,
    )
    subprocess.run(
        [sys.executable, "-c", "import testsimple; assert testsimple.run() == 0"],
        check=True,
    )
    result = {
        "policy": policy,
        "python": sys.version,
        "runtime": runtime,
        "auditwheel_version": importlib.metadata.version("auditwheel"),
        "packaging_version": packaging.__version__,
        "platform_tags": platforms,
        "pip_tags_match": True,
        "repaired_wheel": wheel.name,
        "pip_install": "passed",
        "extension_execution": "passed",
    }
    Path("result.json").write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps(result, indent=2))


def main() -> None:
    parser = argparse.ArgumentParser()
    commands = parser.add_subparsers(dest="operation", required=True)
    commands.add_parser("prepare").add_argument("directory", type=Path)
    commands.add_parser("verify").add_argument("policy")
    args = parser.parse_args()
    if args.operation == "prepare":
        prepare(args.directory)
    else:
        verify(args.policy)


if __name__ == "__main__":
    main()
