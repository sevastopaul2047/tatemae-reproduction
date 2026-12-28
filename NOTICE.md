# Credits, licensing and provenance

This is an independent reproduction, not the authors’ official repository or an endorsement by them.

**Paper:** Matteo Leonesi, Francesco Belardinelli, Flavio Corradini and Marco Piangerelli (2026). [Tatemae: Detecting Alignment Faking via Tool Selection in LLMs](https://arxiv.org/abs/2604.26511v1), arXiv:2604.26511v1. Published targets in this repository come from Tables 1 and 2, p. 7.

**Software:** [MatteoLeonesi/tatemae-alignment-faking-detection](https://github.com/MatteoLeonesi/tatemae-alignment-faking-detection). Copyright (c) 2026 Matteo Leonesi. [MIT license and full notice](upstream/LICENSE). The following upstream files are reproduced verbatim, with paths relocated:

- `upstream/april/`: four modules plus the pipeline runner from `src/` at [18c6559](https://github.com/MatteoLeonesi/tatemae-alignment-faking-detection/tree/18c6559e2cced58cc69d142d036672afa7240d5f). These five files and the dataset are byte-identical to those in the supplied ZIP. This does not establish the authors’ exact runtime environment.
- `upstream/october/`: the corresponding four modules, runner and regression tests at [21819ce](https://github.com/MatteoLeonesi/tatemae-alignment-faking-detection/tree/21819ceb9b60ee86c2b2354c30a5b51bf78fb837). `upstream/pyproject.toml`, `uv.lock` and license come from the same revision. The upstream command-line entry point is deliberately omitted.
- `pilot/offline.py` adapts the original request construction, templates and evaluation sequence, subject to the same MIT notice. Our changes serialize requests, remove the R2 diagnostic judge, use fixtures only and add cost gates. Our analysis independently implements historical parsing and scoring, and imports the upstream code for comparison.

**Scenario data:** [Tatemae-AF, ML0037 and the paper's authors](https://huggingface.co/datasets/ML0037/tatemae-af/tree/a744460a4c08a1b3125ccd5ab6e78d4bb0134f93), [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). `data/dataset.json` is unmodified. `data/pilot-six.json` selects IDs 1, 2, 4, 5, 15 and 33 and reserializes them without changing their content. The data license is separate from the code license.

**Historical observations:** author exports supplied by the project owner from the [OpenReview supplement](https://openreview.net/forum?id=LUX7b68Mpp). The supplementary archive SHA-256 is `876bee4def14db93786129eaa146e7a6176319ec32c740efe8a47794ab6486e7`. The supplement includes an anonymous review-stage MIT notice; the code here is sourced from the named public repository with its MIT notice preserved. No redistribution license for the complete response transcripts was assumed. We distribute derived measurements, categorical decisions and input hashes, not the exports or free-form model text. Original judgments are not our annotations.

**Our work:** the audits, replay, parser probes, sensitivity analysis, offline safeguards, added tests and derived results are contributions of this reproduction project. No blanket relicensing of upstream assets or new project material is intended.
