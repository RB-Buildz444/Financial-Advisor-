"""One reviewed, all-or-nothing input set for V10's audit and replay."""
import argparse
import hashlib
import json
import re
import subprocess
import tempfile
from pathlib import Path
from urllib.request import Request, urlopen


MANIFEST = Path(__file__).resolve().parents[1] / "research" / "v10-market.json"
SOURCE = "https://github.com/Johnbrick123/sp500-data/releases"
METADATA = "https://api.github.com/repos/Johnbrick123/sp500-data/releases/tags/data"
FILES = ("prices.parquet", "membership_intervals.parquet", "recycled_tickers.csv",
         "no_trade_days.csv", "exit_gaps.csv")


def manifest():
    spec = json.loads(MANIFEST.read_text(encoding="utf-8"))
    files = spec["files"]
    if (spec["source"] != SOURCE + "/tag/data" or set(files) != set(FILES)
            or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", spec["version"])
            or not all(re.fullmatch("[0-9a-f]{64}", value) for value in files.values())):
        raise ValueError("Invalid V10 market manifest")
    return spec


def verify(folder):
    """Check every byte before parsing market data, even on a cache hit."""
    spec = manifest()
    failures = []
    for name, expected in spec["files"].items():
        path = Path(folder) / name
        if path.is_symlink() or not path.is_file():
            failures.append(name + " missing or not a regular file")
            continue
        with path.open("rb") as stream:
            actual = hashlib.file_digest(stream, "sha256").hexdigest()
        if actual != expected:
            failures.append(f"{name} expected {expected}, received {actual}")
    if failures:
        raise ValueError(f"V10 {spec['version']} snapshot rejected. Restore the verified "
                         "bundle or review the complete release. " + "; ".join(failures))
    return spec


def check_upstream():
    """Advisory only. A rolling release must never redefine accepted fingerprints."""
    try:
        request = Request(METADATA, headers={"User-Agent": "FinancialAdvisorResearch/10.3"})
        with urlopen(request, timeout=12) as response:
            assets = json.load(response)["assets"]
        current = {a["name"]: a.get("digest") for a in assets}
    except (OSError, ValueError, TypeError, KeyError, AttributeError) as exc:
        print(f"::warning::Upstream comparison unavailable ({type(exc).__name__}). "
              "Local verification remains mandatory.")
        return
    changed = [name for name, sha in manifest()["files"].items()
               if current.get(name) != "sha256:" + sha]
    if changed:
        print("::warning::Upstream differs or lacks a digest for " + ", ".join(changed)
              + ". Keeping the reviewed V10 snapshot. Review changes before updating.")


def download(name, path):
    subprocess.run(["curl", "--fail", "--silent", "--show-error", "--location",
                    "--proto", "=https", "--retry", "2", "--max-time", "210",
                    "--output", str(path), f"{SOURCE}/download/data/{name}"], check=True)


def prepare(folder):
    """Restore only complete snapshots. Never mix cached prices with new side files."""
    folder = Path(folder)
    if folder.is_symlink():
        raise ValueError("V10 snapshot directory cannot be a link")
    if folder.exists():
        if not folder.is_dir() or {entry.name for entry in folder.iterdir()} - set(FILES):
            raise ValueError("Unexpected contents in V10 snapshot")
        return verify(folder)
    manifest()
    folder.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=folder.parent) as work:
        stage = Path(work) / "bundle"
        stage.mkdir()
        for name in FILES:
            download(name, stage / name)
        spec = verify(stage)
        stage.rename(folder)
    return spec


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("folder", type=Path)
    parser.add_argument("--check-upstream", action="store_true")
    args = parser.parse_args()
    if args.check_upstream:
        check_upstream()
    snapshot = prepare(args.folder)
    print(f"Verified V10 snapshot {snapshot['version']} ({len(FILES)} files)")
