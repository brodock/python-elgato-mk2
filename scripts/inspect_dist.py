"""List and verify the current release archives without extracting them."""

import sys
import tarfile
import tomllib
import zipfile
from collections import Counter
from pathlib import Path


def check(path: Path, names: list[str], expected: set[str]) -> None:
    """Reject missing, unexpected or duplicate archive entries."""
    sys.stdout.write(f"{path}:\n")
    for name in sorted(names):
        sys.stdout.write(f"  {name}\n")
    counts = Counter(names)
    problems = {
        "missing": expected - counts.keys(),
        "unexpected": counts.keys() - expected,
        "duplicate": {name for name, count in counts.items() if count > 1},
    }
    errors = [f"{kind}: {', '.join(sorted(files))}" for kind, files in problems.items() if files]
    if errors:
        raise SystemExit(f"{path}: " + "; ".join(errors))


def main() -> None:
    """Compare the wheel and source archive with the project files."""
    version = tomllib.loads(Path("pyproject.toml").read_text())["project"]["version"]
    base = f"elgato_mk2-{version}"
    package = {p.relative_to("src").as_posix() for p in Path("src/elgato_mk2").rglob("*.py")}
    package.update({"elgato_mk2/__init__.py", "elgato_mk2/py.typed"})

    wheel = Path(f"dist/{base}-py3-none-any.whl")
    metadata = {"METADATA", "WHEEL", "RECORD", "licenses/LICENSE"}
    with zipfile.ZipFile(wheel) as archive:
        check(wheel, archive.namelist(), package | {f"{base}.dist-info/{name}" for name in metadata})

    source = Path(f"dist/{base}.tar.gz")
    files = {".gitignore", "LICENSE", "README.md", "pyproject.toml", "PKG-INFO", "uv.lock"}
    files.update(f"src/{name}" for name in package)
    for pattern in ("tests/**/*.py", "tests/fixtures/*.json", "examples/**/*.py"):
        files.update(p.as_posix() for p in Path().glob(pattern))
    with tarfile.open(source) as tar:
        for member in tar:
            if not member.isfile():
                message = f"{source}: unexpected non-file entry: {member.name}"
                raise SystemExit(message)
        check(source, tar.getnames(), {f"{base}/{name}" for name in files})
        lockfile = tar.extractfile(f"{base}/uv.lock")
        if lockfile is None or lockfile.read() != Path("uv.lock").read_bytes():
            message = f"{source}: archived uv.lock differs from the project lockfile"
            raise SystemExit(message)


if __name__ == "__main__":
    main()
