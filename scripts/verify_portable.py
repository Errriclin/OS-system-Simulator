"""Exercise the frozen Windows app outside the source tree and Python PATH."""
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from gui.bridge import Kernel


def check_disk(disk, library, create):
    kernel = Kernel(Path(disk), Path(library))
    try:
        if create:
            kernel.command("create /usr/qa.t", "持久化验证 # portable\n")
            kernel.command("run /bin/p01.e")
            for _ in range(30):
                kernel.step()
            assert kernel.snapshot()["sim"]["results"], "No completed process"
        assert kernel.read("/usr/qa.t") == "持久化验证 # portable\n"
        kernel.check()
    finally:
        kernel.close()


def main():
    lines = []
    with tempfile.TemporaryDirectory(prefix="portable-", dir=str(ROOT / "build")) as temporary:
        folder = Path(temporary) / "便携验证 含空格" / "OSLab"
        shutil.copytree(ROOT / "dist" / "OSLab", folder)
        executable = folder / "OSLab.exe"
        disk = folder / "data" / "disk"
        environment = os.environ.copy()
        environment["PATH"] = str(Path(os.environ["SystemRoot"]) / "System32")
        environment.pop("PYTHONHOME", None)
        environment.pop("PYTHONPATH", None)
        startup = subprocess.STARTUPINFO()
        startup.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        startup.wShowWindow = subprocess.SW_HIDE

        def launch(path=None):
            command = [str(executable), "--smoke"]
            if path is not None:
                command.extend(["--disk", str(path)])
            return subprocess.run(command, cwd=temporary, env=environment,
                                  startupinfo=startup, timeout=30).returncode

        assert launch() == 0, "Frozen GUI smoke failed"
        assert disk.stat().st_size == 16384, "Initial disk size differs"
        lines.append("PASS: copied Windows x64 bundle launches from a Chinese path with spaces and unrelated working directory")
        lines.append("PASS: PATH excludes Python and compiler directories; first launch creates a 16,384-byte disk beside the executable")
        checker = [sys.executable, str(Path(__file__).resolve()), "--check-disk",
                   str(disk), str(folder / "_internal" / "os_core.dll")]
        subprocess.run(checker + ["create"], check=True, timeout=30)
        digest = hashlib.sha256(disk.read_bytes()).hexdigest()
        assert launch() == 0, "Frozen GUI restart failed"
        assert hashlib.sha256(disk.read_bytes()).hexdigest() == digest
        subprocess.run(checker + ["read"], check=True, timeout=30)
        lines.append("PASS: packaged C kernel executes a process; GUI restart preserves exact disk bytes and UTF-8 file contents")
        damaged = folder / "invalid-disk"
        damaged.write_bytes(b"invalid disk: must be preserved")
        assert launch(damaged) == 1, "Invalid disk must fail startup"
        assert damaged.read_bytes() == b"invalid disk: must be preserved"
        lines.append("PASS: invalid existing disk fails startup without modifying the file")
    destination = ROOT / "output" / "portable-verification.txt"
    destination.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "--check-disk":
        check_disk(sys.argv[2], sys.argv[3], sys.argv[4] == "create")
    else:
        main()
