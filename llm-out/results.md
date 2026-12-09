# Evaluation results (DeployLens 1.0.0)

Seeds [101, 202, 303], scale full, finished 2026-12-08T23:34:38.656995+00:00.

| rule | TP | FP | FN | precision | recall |
|---|---:|---:|---:|---:|---:|
| DL001 | 3 | 0 | 0 | 100% | 100% |
| DL003 | 6 | 0 | 0 | 100% | 100% |
| DL004 | 3 | 0 | 0 | 100% | 100% |
| DL005 | 3 | 0 | 0 | 100% | 100% |
| DL006 | 6 | 0 | 0 | 100% | 100% |
| DL007 | 3 | 0 | 0 | 100% | 100% |
| DL008 | 3 | 0 | 0 | 100% | 100% |
| DL009 | 3 | 0 | 0 | 100% | 100% |
| DL010 | 3 | 0 | 0 | 100% | 100% |
| **all** | 33 | 0 | 0 | **100%** | **100%** |

Recommended index keys matching ground truth: 12/12.
False positives on healthy controls: 0.
Verified fixes: 18/18 (100%); median P95 change of verified index fixes: -95.0%.

## Baseline: qwen3.5:2b reading raw profiler entries (seeds [101])

| | precision | recall | TP | FP | FN |
|---|---:|---:|---:|---:|---:|
| DeployLens | 100% | 100% | 33 | 0 | 0 |
| LLM baseline | 25% | 27% | 3 | 9 | 8 |

Time: scan 3.1 s, verify 21.0 s, baseline 935.0 s.
