# Report card: TermiGen environments

Source: https://github.com/ucsb-mlsec/terminal-bench-env

- Tasks audited: **3566** (statically), **59** executed in Docker
- Conclusive runs: **59**; clean: **0** (0% of conclusive)
- Flagged with a defect: **3566** (100% of all tasks)

| Verdict | Tasks |
|---|---|
| No reference solution | 3566 |

**No reference solution: 3566 tasks** (first ten: `R_package_dependency_missing_medium`, `Rscript_segfault_debugging_hard`, `Rscript_segfault_debugging_medium`, `a_b_testing_models_hard`, `a_b_testing_models_medium`, `a_star_pathfinding_hard`, `a_star_pathfinding_medium`, `aar_android_library_packaging_hard`, `aar_android_library_packaging_medium`, `abc_synthesis_optimization_hard`).

## Tests that pass before the agent does anything

These verifiers are all-or-nothing, but some of their individual tests already pass on the untouched environment, which means those tests carry no signal.

| Task | Tests passing on no-op |
|---|---|
| `multiprocessing_pickle_error_lambda_hard` | 4 of 8 |
| `gan_training_instability_hard` | 2 of 8 |
| `nohup_output_redirection_missing_medium` | 2 of 12 |
| `alt_ergo_polymorphic_types_hard` | 1 of 8 |
| `ray_plasma_store_capacity_hard` | 1 of 8 |
| `opencl_kernel_build_failure_medium` | 1 of 9 |
| `crossencoder_reranking_medium` | 1 of 11 |
| `kubectl_service_selector_mismatch_hard` | 1 of 12 |
| `multiprocessing_pickle_error_lambda_medium` | 1 of 12 |

## Static findings

| Check | Severity | Tasks |
|---|---|---|
| S001 No reference solution | error | 3566 |
| S007 Verifier reads /solution | warn | 411 |
| S015 Instruction is a long step list | info | 6 |
| S005 Verifier code is copied into the agent's image | warn | 5 |
| S016 Multi-container task | info | 5 |

