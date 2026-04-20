from __future__ import annotations

import argparse
import json
import shutil
import zipfile
from pathlib import Path

from quality.optimizer import optimise_submission_from_file
from quality.validator import validate_submission_file
from solver.core import LevelSpec


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run full pre-submit quality gate and package artefacts.")
    parser.add_argument(
        "--levels",
        nargs="+",
        required=True,
        help="One or more level JSON files (for example: 1.txt 2.txt 3.txt 4.txt).",
    )
    parser.add_argument(
        "--output-dir",
        default="outputs",
        help="Directory where generated output .txt files will be written.",
    )
    parser.add_argument(
        "--submission-dir",
        default="submission",
        help="Directory where packaged artefacts will be created.",
    )
    parser.add_argument(
        "--source-zip-name",
        default="source_code.zip",
        help="Filename for zipped source code.",
    )
    return parser.parse_args()


def _output_name(level_path: Path, level_number: int) -> str:
    stem = level_path.stem.lower()
    if stem.isdigit():
        return f"level{stem}_output.txt"
    return f"level{level_number}_{stem}_output.txt"


def _json_stable_text(data: dict) -> str:
    return json.dumps(data, sort_keys=True, separators=(",", ":"))


def _collect_source_files(root: Path) -> list[Path]:
    include_roots = [
        root / "solver",
        root / "quality",
        root / "solve.py",
        root / "pre_submit.py",
        root / "README.md",
    ]
    files: list[Path] = []
    for item in include_roots:
        if item.is_file():
            files.append(item)
            continue
        if item.is_dir():
            for path in item.rglob("*"):
                if path.is_file() and "__pycache__" not in path.parts:
                    files.append(path)
    return files


def _zip_sources(root: Path, destination_zip: Path) -> None:
    files = _collect_source_files(root)
    destination_zip.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(destination_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for file_path in files:
            zf.write(file_path, arcname=file_path.relative_to(root))


def main() -> None:
    args = parse_args()
    root = Path.cwd()
    output_dir = Path(args.output_dir).resolve()
    submission_dir = Path(args.submission_dir).resolve()
    submission_dir.mkdir(parents=True, exist_ok=True)
    output_dir.mkdir(parents=True, exist_ok=True)

    all_passed = True
    report_rows: list[dict[str, str]] = []

    for level_raw in args.levels:
        level_path = Path(level_raw).resolve()
        if not level_path.exists():
            print(f"[FAIL] Missing level file: {level_path}")
            all_passed = False
            continue

        with level_path.open("r", encoding="utf-8") as file:
            level_data = json.load(file)
        level_number = LevelSpec.from_json(level_data).level_number
        output_name = _output_name(level_path, level_number)
        output_path = output_dir / output_name

        first = optimise_submission_from_file(level_path)
        second = optimise_submission_from_file(level_path)

        is_deterministic = _json_stable_text(first.submission) == _json_stable_text(second.submission)
        with output_path.open("w", encoding="utf-8") as file:
            json.dump(first.submission, file, indent=2, ensure_ascii=False)
            file.write("\n")

        validation = validate_submission_file(str(level_path), str(output_path))
        status = validation.valid and is_deterministic
        all_passed = all_passed and status

        report_rows.append(
            {
                "level": str(level_number),
                "file": output_name,
                "valid": "PASS" if validation.valid else "FAIL",
                "deterministic": "PASS" if is_deterministic else "FAIL",
                "score": f"{validation.score.final_score:.3f}",
                "time_s": f"{validation.metrics.race_time_s:.3f}",
                "crashes": str(validation.metrics.crashes),
                "blowouts": str(validation.metrics.blowouts),
            }
        )

    print("=== PRE-SUBMIT REPORT ===")
    for row in report_rows:
        print(
            f"Level {row['level']}: valid={row['valid']} deterministic={row['deterministic']} "
            f"score={row['score']} time_s={row['time_s']} crashes={row['crashes']} blowouts={row['blowouts']} "
            f"output={row['file']}"
        )

    if not report_rows:
        print("[FAIL] No valid level inputs were processed.")
        raise SystemExit(1)

    _zip_sources(root, submission_dir / args.source_zip_name)
    for row in report_rows:
        src = output_dir / row["file"]
        if src.exists():
            shutil.copy2(src, submission_dir / row["file"])

    if all_passed:
        print(f"[PASS] Quality gate passed. Source ZIP + outputs in {submission_dir}")
        raise SystemExit(0)

    print(f"[FAIL] Quality gate failed. Review outputs in {submission_dir}")
    raise SystemExit(2)


if __name__ == "__main__":
    main()
