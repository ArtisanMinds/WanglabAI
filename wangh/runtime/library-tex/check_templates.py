"""Compile the installed Library catalog against a candidate compiler image."""
import argparse
import json
import shutil
import subprocess
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path


ROOT = Path(__file__).resolve().parents[3]
CATALOG = ROOT / "backend/open_webui/utils/library/tex_templates"


def compile_template(job):
    image, folder, template = job
    with tempfile.TemporaryDirectory() as directory:
        sources = Path(directory) / "sources"
        sources.mkdir()
        output = Path(directory) / "output"
        output.mkdir()
        # The host caller owns the enclosing private directory, and the container runs as nobody.
        output.chmod(0o777)
        for name, path in template["files"].items():
            destination = sources / name
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(folder / path, destination)
        result = subprocess.run(
            ["docker", "run", "--rm", "--network", "none", "--read-only", "--cpus", "1",
             "--memory", "768m", "--memory-swap", "768m", "--pids-limit", "64",
             "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
             "--tmpfs", "/tmp:rw,noexec,nosuid,nodev,size=128m,mode=1777",
             "--mount", f"type=bind,src={sources},dst=/sources,readonly",
             "--mount", f"type=bind,src={output},dst=/output", image, "compile", "main.tex"],
            capture_output=True, timeout=100,
        )
        if result.returncode:
            return template["id"], False, result.stderr.decode(errors="replace")[-2300:]
        response = json.loads((output / "result.json").read_text())
        if response.get("pdf"):
            with (output / "result.pdf").open("rb") as pdf:
                if pdf.read(5) == b"%PDF-":
                    return template["id"], True, ""
        return template["id"], False, response.get("error", "Invalid PDF")[-2300:]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("image")
    args = parser.parse_args()
    jobs = []
    for manifest in [CATALOG / "catalog.json", *sorted(CATALOG.glob("*/manifest.json"))]:
        items = json.loads(manifest.read_text())
        jobs.extend((args.image, manifest.parent, item) for item in (items if isinstance(items, list) else [items]))
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(compile_template, jobs))
    for key, passed, detail in results:
        print(key, "OK" if passed else detail)
    print(f"{sum(passed for _, passed, _ in results)}/{len(results)} compiled")
    raise SystemExit(any(not passed for _, passed, _ in results))
