# Performance Measurements

Date: 2026-12-29
Environment: Python 3.13.5, OpenCode v2.7.0, Linux host, temporary isolated project root with 1 task,
1 wave, 8 plan reviews and ~10 files; wall-clock subprocess time (includes Python startup and JSON
rendering), no model inference.

Raw JSON: `audit/verification/performance-measurements.json`.

| Operation | Runs | Median | Min | Max |
| --- | ---: | ---: | ---: | ---: |
| `init` (incl. render) | 1 | 83.0 ms | 83.0 ms | 83.0 ms |
| `status` | 5 | 77.2 ms | 76.6 ms | 79.1 ms |
| `validate` (early project) | 5 | 77.2 ms | 75.9 ms | 79.4 ms |
| `discovery-import` + render | 1 | 79.6 ms | 79.6 ms | 79.6 ms |
| `plan-import` (archive/render) | 1 | 84.0 ms | 84.0 ms | 84.0 ms |
| `validate` (PLAN_REVIEW) | 5 | 77.1 ms | 76.5 ms | 79.7 ms |
| `task-assign` (baseline snapshot) | 1 | 85.2 ms | 85.2 ms | 85.2 ms |
| `task-result` (baseline diff/render) | 1 | 84.9 ms | 84.9 ms | 84.9 ms |
| `validate` (after task) | 5 | 76.8 ms | 76.0 ms | 77.7 ms |

Interpretation: typical state operations on a small project complete under 100 ms (well under the
NFR-007 target of 1 s). Baseline snapshot hashing in `task-assign`/`task-result` scales with the
number and size of non-ignored repository files; heavy/generated directories are excluded. Large
repositories were not benchmarked; the current test-suite runtime (~229 s for 97 tests) is dominated by spawning many
isolated subprocesses and hashing temporary roots, not by a single state operation.
