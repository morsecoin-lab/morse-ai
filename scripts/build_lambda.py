"""Build a Python 3.12 x86_64 Lambda ZIP from locked production wheels."""

import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

ROOT = Path(__file__).resolve().parents[1]


def build() -> None:
    output = ROOT / "dist" / "morse-ai-lambda.zip"
    output.parent.mkdir(exist_ok=True)
    with TemporaryDirectory(dir=output.parent) as temp:
        work = Path(temp)
        packages = work / "packages"
        requirements = work / "requirements.txt"
        subprocess.run(
            [
                "uv",
                "export",
                "--locked",
                "--no-dev",
                "--no-emit-project",
                "--quiet",
                "--output-file",
                str(requirements),
            ],
            cwd=ROOT,
            check=True,
        )
        subprocess.run(
            [
                "uv",
                "pip",
                "install",
                "--target",
                str(packages),
                "--python-version",
                "3.12",
                "--python-platform",
                "x86_64-manylinux_2_28",
                "--only-binary",
                ":all:",
                "--require-hashes",
                "--no-deps",
                "-r",
                str(requirements),
            ],
            cwd=ROOT,
            check=True,
        )
        archive = work / output.name
        files = {
            p.relative_to(packages).as_posix(): p
            for p in packages.rglob("*")
            if p.is_file()
            and "__pycache__" not in p.parts
            and p.relative_to(packages).parts[0] not in ("bin", "Scripts")
        }
        for p in (ROOT / "src" / "morse_ai").glob("*.py"):
            files["morse_ai/" + p.name] = p
        with ZipFile(archive, "w") as z:
            for name, p in sorted(files.items()):
                if p.name.startswith(".env") or p.suffix in (".pyd", ".dll", ".sqlite3", ".key"):
                    raise ValueError(f"Unexpected file: {name}")
                info = ZipInfo(name)
                info.create_system = 3
                info.external_attr = 0o100644 << 16
                z.writestr(info, p.read_bytes(), compress_type=ZIP_DEFLATED)
        with ZipFile(archive) as z:
            if z.testzip() or "morse_ai/pipeline.py" not in files:
                raise ValueError("Invalid ZIP")
            size = sum(i.file_size for i in z.infolist())
            if size > 250 * 1024**2 or archive.stat().st_size > 50 * 1024**2:
                raise ValueError("Package exceeds console upload limits")
        archive.replace(output)
        print(f"{output} ({output.stat().st_size:,} bytes, expanded {size:,})")


if __name__ == "__main__":
    build()
