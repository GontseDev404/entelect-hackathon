# Entelect GP Solver

Deterministic strategy generator for Entelect Grand Prix level files, with independent validation and scoring.

## Solve a single level

```bash
python solve.py --input "C:/path/to/level.json" --output "C:/path/to/output.txt" --mode optimise --report
```

`--mode` options:
- `optimise` (default): runs deterministic parameter search for higher score.
- `baseline`: runs baseline heuristics only.

## Full pre-submit quality gate

```bash
python pre_submit.py --levels "C:/path/1.txt" "C:/path/2.txt" "C:/path/3.txt" "C:/path/4.txt"
```

This performs:
- deterministic optimisation
- independent rule replay validation
- score calculation (Level 1 to 4 formulas)
- determinism re-check
- packaging of source ZIP + output files into `submission/`

## Notes

- Output file content is valid JSON as required by the submission format.
- Strategy generation is deterministic for the same input file.
- Supports all four submission levels in one solver and scorer:
  - Level 1: track speed and braking strategy
  - Level 2: fuel + pit stop decisions
  - Level 3: weather-aware tyre and speed adjustments
  - Level 4: tyre degradation + limited tyre set management

