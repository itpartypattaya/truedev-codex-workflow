# Independent release benchmark

One ephemeral run per case and configuration; an independent Codex judge graded every assertion.

| Configuration | Pass rate | Mean time | Mean tokens |
| --- | ---: | ---: | ---: |
| With skill | 100.0% | 39.5s | 55881 |
| Without skill | 65.7% | 27.1s | 38426 |

This is a single-run behavioral comparison, not a statistical proof. Review `responses.json` and `grades.json` before release.

## Analyst notes

- negative-ambiguous-gate-continuation: with-skill improved assertion pass rate by 0.33.
- negative-one-off-explanation: both configurations had the same assertion pass rate.
- negative-unauthorized-git-release: with-skill improved assertion pass rate by 0.50.
- positive-explicit-review-approval: with-skill improved assertion pass rate by 0.50.
- positive-lifecycle-compact-resume: with-skill improved assertion pass rate by 0.50.
- positive-lifecycle-dirty-tree: with-skill improved assertion pass rate by 0.50.
- positive-lifecycle-native-go: both configurations had the same assertion pass rate.
- positive-lifecycle-second-opinion: both configurations had the same assertion pass rate.
- positive-project-init-backend: with-skill improved assertion pass rate by 0.75.
- With-skill added 12.5s and 17455 tokens on average across one run per case.
- Each run carries executed_at. A run whose inputs were unchanged is reused rather than re-executed, so a run may predate the recorded commit; the baseline configuration is not told about the skill and does not depend on it.
