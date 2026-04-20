# Entelect GP Solver

Deterministic strategy generator for the Entelect Grand Prix hackathon.  
The solver reads a level JSON file, builds a race plan, validates it against the rule set, and can package the source and outputs for submission.

## What this project solves

The competition asks for a program that generates a valid race strategy for one or more laps. The strategy must decide:

- which tyre set to start on
- what speed to target on each straight
- where to start braking before each corner
- when to pit for tyres and/or fuel

The objective is to finish as fast as possible while staying inside the race rules and scoring well on time, fuel usage, and tyre usage.

## Problem summary

The extracted rules in [`problem_statement_extracted.txt`](problem_statement_extracted.txt) describe a racing simulation with the following core ideas:

- the track is a fixed sequence of straights and corners
- the car accelerates and brakes at constant rates on straights
- corners have a maximum safe speed based on tyre friction and corner radius
- weather changes over time and affects acceleration, braking, friction, and tyre wear
- fuel becomes important from Level 2 onwards
- tyre choice and pit strategy matter from Level 3 onwards
- tyre degradation and blowouts become important from Level 4 onwards
- invalid corner entry causes a crash, which puts the car into crawl mode
- running out of fuel or blowing a tyre causes limp mode until a pit stop fixes it

The submission format is a JSON document containing:

- `initial_tyre_id`
- a lap-by-lap list of segment actions
- optional pit instructions at the end of each lap

## What I built

This repository contains a deterministic solver and a supporting quality pipeline:

- `solver/core.py` builds the actual race strategy
- `quality/validator.py` simulates the race and checks that the submission is valid
- `quality/scoring.py` calculates the score
- `quality/optimizer.py` tries a small set of solver configurations and keeps the best valid result
- `solve.py` is the main command-line entry point for generating a single submission file
- `pre_submit.py` runs the full pre-submit flow and packages the artefacts

In practice, the solver:

- picks an initial tyre compound based on the race conditions
- plans conservative straight-line targets and braking points
- looks ahead at upcoming corners
- adapts to weather changes
- decides when a pit stop is worth taking
- manages fuel and tyre wear on the later levels

The output is deterministic, so the same input level produces the same submission every time.

## Repository layout

```text
.
|-- fixtures/              sample level JSON files
|-- quality/               validation, scoring, and optimisation
|-- solver/                strategy generation logic
|-- tests/                 basic quality pipeline tests
|-- solve.py               single-level submission generator
|-- pre_submit.py          full validation and packaging flow
|-- outputs/               generated output files
|-- submission/            submission-ready artefacts
`-- problem_statement_extracted.txt
```

## Usage

### Generate a submission for one level

```bash
python solve.py --input "C:/path/to/level.json" --output "C:/path/to/output.txt" --mode optimise --report
```

Options:

- `--mode optimise` runs the deterministic optimisation pass
- `--mode baseline` uses the baseline solver directly
- `--report` prints validation and score information

### Run the full pre-submit gate

```bash
python pre_submit.py --levels "C:/path/1.txt" "C:/path/2.txt" "C:/path/3.txt" "C:/path/4.txt"
```

This will:

- generate an output file for each level
- validate each submission against the rules
- re-check determinism
- calculate scores
- package the source and outputs into `submission/`

## Levels

- Level 1: track handling, braking, and safe corner speed
- Level 2: fuel management and pit stops
- Level 3: weather-aware tyre and speed strategy
- Level 4: tyre degradation, blowout avoidance, and limited tyre sets

## Validation approach

The validator simulates the race from the submitted JSON and checks:

- track segment order and IDs
- speed limits on straights and corners
- crash and limp-mode behaviour
- fuel usage
- tyre degradation and blowouts
- pit stop behaviour
- overall score calculation

The tests in `tests/test_quality_pipeline.py` cover the main pipeline paths, including validation, scoring boundaries, weather cycling, blowout handling, and optimisation determinism.

## Notes

- The extracted statement and the code both use SI units throughout.
- Generated artefacts are kept in `outputs/` and `submission/`.
- The PDF in the repository is the original problem statement, while `problem_statement_extracted.txt` is the text version used for quick reference.
