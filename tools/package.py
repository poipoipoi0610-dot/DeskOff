"""Build portable release archives. The source tree never contains downloaded runtimes."""
import argparse
import hashlib
import io
import os
from pathlib import Path
import shutil
import subprocess
import tarfile
import tempfile
import urllib.request
import zipapp
import zipfile

ROOT = Path(__file__).resolve().parents[1]
VERSION = "1.0.0"
PYTHON = "3.14.10"
# SHA-256 values from the corresponding CPython release at python.org.
RUNTIMES = {
    "windows-x64": ("amd64", "90905e64a840557d8c1bc4f5b74db3d7ee85e3ffb217611cac1c7813acea4159"),
    "windows-arm64": ("arm64", "bbe116bb1248820359cbf25127ac5c7794ea161869d83686cfbc9a45203ff836"),
}


def zip_application(work):
    stage = work / "app"
    shutil.copytree(ROOT / "deskoff", stage / "deskoff", ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "._*"))
    app = work / "deskoff.pyz"
    (stage / "__main__.py").write_text("from deskoff.app import main\nraise SystemExit(main())\n", encoding="utf-8")
    zipapp.create_archive(stage, app, interpreter="/usr/bin/env python3", compressed=True)
    return app


def build(platform, output, work, app):
    stem = f"DeskOff-{VERSION}-{platform}"
    directory = work / stem
    directory.mkdir()
    shutil.copyfile(ROOT / "README.md", directory / "README.md")
    if platform == "linux":
        shutil.copyfile(app, directory / "deskoff")
        shutil.copyfile(ROOT / "linux/install.sh", directory / "install.sh")
        dest = output / (stem + ".tar.gz")
        with tarfile.open(dest, "w:gz") as archive:
            for path in sorted(directory.iterdir()):
                data = path.read_bytes()
                info = tarfile.TarInfo(stem + "/" + path.name)
                info.size, info.mode = len(data), (0o644 if path.suffix == ".md" else 0o755)
                archive.addfile(info, io.BytesIO(data))
    else:
        arch, digest = RUNTIMES[platform]
        url = f"https://www.python.org/ftp/python/{PYTHON}/python-{PYTHON}-embed-{arch}.zip"
        with urllib.request.urlopen(url, timeout=90) as response:
            runtime = response.read()
        if hashlib.sha256(runtime).hexdigest() != digest:
            raise ValueError("CPython archive checksum mismatch")
        with zipfile.ZipFile(io.BytesIO(runtime)) as archive:
            archive.extractall(directory / "runtime")
        # The embedded interpreter has an explicit module search path.
        path_file = directory / "runtime" / "python314._pth"
        with path_file.open("a", encoding="ascii") as stream:
            stream.write("\n../deskoff.pyz\n")
        shutil.copyfile(app, directory / "deskoff.pyz")
        go = os.getenv("GO", "go")
        goroot = Path(subprocess.check_output([go, "env", "GOROOT"], text=True).strip())
        shutil.copyfile(goroot / "LICENSE", directory / "runtime/GO-LICENSE.txt")
        env = dict(os.environ, GOOS="windows", GOARCH=arch, CGO_ENABLED="0")
        subprocess.run([go, "build", "-trimpath", "-ldflags=-s -w",
                        "-o", str(directory / "DeskOff.exe"), str(ROOT / "tools/launcher_windows.go")],
                       env=env, check=True)
        dest = output / (stem + ".zip")
        with zipfile.ZipFile(dest, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            for path in sorted(directory.rglob("*")):
                if path.is_file():
                    archive.write(path, path.relative_to(work))
    print(dest, flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("platforms", nargs="+", choices=["linux", *RUNTIMES])
    parser.add_argument("--out", type=Path, default=ROOT / "dist")
    args = parser.parse_args()
    args.out.mkdir(exist_ok=True, parents=True)
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        app = zip_application(work)
        for platform in args.platforms:
            build(platform, args.out, work, app)
