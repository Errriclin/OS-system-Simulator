"""Create the portable app and editable source delivery archives."""
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / "output"


def archive(destination, paths, base):
    with ZipFile(destination, "w", compression=ZIP_DEFLATED, compresslevel=6) as result:
        for path in sorted(set(paths)):
            if path.is_file() and "__pycache__" not in path.parts and path.suffix != ".pyc":
                result.write(path, path.relative_to(base).as_posix())
    print(destination)


def main():
    OUTPUT.mkdir(exist_ok=True)
    application = ROOT / "dist" / "OSLab"
    if not (application / "OSLab.exe").is_file():
        raise SystemExit("Build the portable application first with scripts/package.ps1")
    # Release archives start with a fresh disk; never include a user's local data.
    portable = [path for path in application.rglob("*")
                if "data" not in path.relative_to(application).parts]
    archive(OUTPUT / "OSLab-Windows-x64.zip", portable, ROOT / "dist")
    sources = []
    for name in ("include", "src", "gui", "tests", "scripts", "docs"):
        sources.extend((ROOT / name).rglob("*"))
    for name in ("CMakeLists.txt", "README.md", "INTERFACE.md", "launch.cmd", ".gitignore"):
        sources.append(ROOT / name)
    archive(OUTPUT / "OSLab-Source.zip", sources, ROOT)


if __name__ == "__main__":
    main()
