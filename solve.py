from __future__ import annotations

import argparse
import json
from pathlib import Path

from quality.optimizer import optimise_submission_from_file
from quality.validator import validate_submission_data
from solver.core import build_submission


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Generate Entelect Grand Prix race strategy output.")
    parser.add_argument("--input", required=True, help="Path to the level JSON input file")
    parser.add_argument("--output", required=True, help="Path to output .txt (JSON content)")
    parser.add_argument(
        "--mode",
        choices=["baseline", "optimise"],
        default="optimise",
        help="Use baseline heuristics or run deterministic optimisation pass (default: optimise).",
    )
    parser.add_argument("--report", action="store_true", help="Print validation and score summary.")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    if args.mode == "optimise":
        optimisation = optimise_submission_from_file(args.input)
        submission = optimisation.submission
        validation = optimisation.validation
    else:
        submission = build_submission(args.input)
        with open(args.input, "r", encoding="utf-8") as file:
            level_data = json.load(file)
        validation = validate_submission_data(level_data, submission)

    output_path = Path(args.output)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with output_path.open("w", encoding="utf-8") as file:
        json.dump(submission, file, indent=2, ensure_ascii=False)
        file.write("\n")

    if args.report:
        status = "PASS" if validation.valid else "FAIL"
        print(f"validation={status}")
        print(f"race_time_s={validation.metrics.race_time_s:.3f}")
        print(f"fuel_used_l={validation.metrics.fuel_used_l:.3f}")
        print(f"crashes={validation.metrics.crashes}")
        print(f"blowouts={validation.metrics.blowouts}")
        print(f"final_score={validation.score.final_score:.3f}")
        if validation.errors:
            for err in validation.errors:
                print(f"error: {err}")


if __name__ == "__main__":
    main()
