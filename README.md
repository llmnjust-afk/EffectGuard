# EffectGuard

EffectGuard checks proposed tool effects against an authorization before a tool changes state. This checkout contains the runtime, deterministic experiments, tests and the analysis code for the paired reference coverage study.

| Code | Purpose |
| --- | --- |
| [EffectGuard](src/agentdojo/effectguard/) | Authorization, canonicalization, provenance, reservations, connectors and confinement |
| [AgentDojo components](src/agentdojo/) | Task suites, simulated tools and execution interfaces used by the experiments |
| [EffectPathBench](effectpathbench/) | 28 scripted scenarios across seven policy modes |
| [Experiment tools](experiment_tools/) | Trace validation, paired statistics, local service checks and cost measurements |
| [Reference coverage](studies/reference_coverage/) | Initial and expanded analyses of task outcomes, draft ratings, reference coverage and state changes |
| [Tests](tests/) | Runtime and analysis regression checks |

## Expanded reference coverage study

Use the separate **v11 replication ZIP** for the expanded evidence round. Supply the ZIP itself, without extracting it. Its inputs include prior tool replies and the second round of proposal ratings. These inputs are absent from the older Git snapshot. The source-only checkout keeps the observations and reviewer files outside the branch.

From the repository root with Python 3.11 or 3.12, set `PACKAGE` to the local replication ZIP. The statistical analyses require only the standard library.

~~~sh
PACKAGE=/path/to/replication.zip
python3 -B studies/reference_coverage/verify.py --replication "$PACKAGE" --checksums-only
python3 -B studies/reference_coverage/verify.py --replication "$PACKAGE" --output runs/local/expanded
~~~

The verifier reads named data entries from the ZIP. It checks the input hashes against the local [manifest](studies/reference_coverage/manifest.json) and runs the code from this checkout. It never executes scripts from the ZIP. The 17 statistical steps rebuild 46 files, including three intermediate tables omitted from the distribution. The checksum-only mode checks the 43 distributed outputs. The output path must be new.

After installing the project dependencies described below, add `--replay` for an 18th step. It uses the five existing AgentDojo tool modules after checking their digests. It compares 128 simulated state changes or denials for 64 proposals and checks eight automatic invitations. The following commands use recorded observations and local tools only.

~~~sh
python -B studies/reference_coverage/verify.py --replication "$PACKAGE" --replay
EFFECTGUARD_REPLICATION_ZIP="$PACKAGE" python -m unittest tests.test_expanded_coverage
~~~

| Analysis | Regenerated files under the chosen output directory |
| --- | --- |
| [Proposal ratings and policy decisions](studies/reference_coverage/audit/review.py) | `audit/review.tsv`, `audit/review.json` |
| [Cost comparisons and scenario exclusions](studies/reference_coverage/audit/sensitivity.py) | `audit/sensitivity.json`, `paper/evidence/costs.tex`, `paper/evidence/omissions.tex` |
| Label assignments, enlarged reference pools and local edits | `audit/assignments.tsv`, `audit/expanded_pool.tsv`, `audit/local_edits.tsv` |
| [Linked-session bounds and currency sensitivity](studies/reference_coverage/recheck/bounds.py) | `recheck/bounds.json` |

The expanded analysis counts distinct cards for agreement and links each call back to its card for policy comparisons. The primary analysis keeps disagreements separate. Adjudication and alternative scoring rules are supplementary. Empty intervals in the loss comparison indicate that the checklist never attains the minimum for any nonnegative cost ratio.

## Initial review from a Git clone

Use a full clone for offline access to the historical inputs. From the repository root, these commands need only Git and Python 3.11 or later.

~~~sh
python3 -B -m effectpathbench --adapter reference --output runs/local/reference
python3 -B studies/reference_coverage/verify.py
~~~

With no package supplied, the verifier reproduces the initial review. It checks the 10 analysis programs and 33 data inputs against the [manifest](studies/reference_coverage/manifest.json). It rebuilds 26 outputs in a temporary directory and checks each digest. Pass `--output runs/local/coverage` to keep the regenerated files in a **new** folder, or `--checksums-only` to check the archived files without recomputing. These steps use recorded observations and do not contact model providers.

## Run the implementation

Use a fresh virtual environment to isolate the local `agentdojo` package. Run the following commands from the repository root.

~~~sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -e '.[test]'
python -m effectpathbench --adapter agentdojo --output runs/local/agentdojo
python -m experiment_tools.fresh_agentdojo_experiment runs/local/trace
python -m pytest -q
~~~

Use a fresh path for each trace. The service tests start temporary servers on `127.0.0.1`. Some runtime tests require Linux multiprocessing support.

## Data for shallow clones and source downloads

The expanded statistical run uses the separate replication ZIP even in a shallow clone. For the initial study and the runtime examples, the [snapshot reader](src/agentdojo/_snapshot.py) reads the required study inputs and simulator configuration from [the last full snapshot](https://github.com/llmnjust-afk/EffectGuard/tree/bf0c4c08d589c6bc8b5c3c692984fe45973e5e1e) in local Git history. It reads named files without switching branches. Analysis code always comes from the current checkout. The snapshot also contains the [original study guide](https://github.com/llmnjust-afk/EffectGuard/blob/bf0c4c08d589c6bc8b5c3c692984fe45973e5e1e/studies/reference_coverage/README.md) and historical outputs.

For a shallow clone, fetch the snapshot once.

~~~sh
git fetch --depth=1 origin bf0c4c08d589c6bc8b5c3c692984fe45973e5e1e
~~~

For a source ZIP or a standalone wheel, extract the [data snapshot](https://github.com/llmnjust-afk/EffectGuard/archive/bf0c4c08d589c6bc8b5c3c692984fe45973e5e1e.zip) separately and set `EFFECTGUARD_DATA_ROOT` to its extracted root, the directory containing `src/` and `studies/`.

## 中文说明

当前分支保留运行时、实验程序、统计分析、测试及必要的工程配置。使用 v11 匿名复现 ZIP 时，按上文设置 `PACKAGE` 并使用 `--replication "$PACKAGE"`，可重建补证后的草稿评分、分模型代价、逐场景删除和会话敏感性分析。安装项目依赖后，加入 `--replay` 即可核验模拟状态变化。初评数据保留在历史快照中，直接运行 `python3 -B studies/reference_coverage/verify.py` 会复现初评结果。两种模式均不请求模型服务。

## Attribution

The simulator builds on [AgentDojo](https://github.com/ethz-spylab/agentdojo) by Edoardo Debenedetti, Jie Zhang, Mislav Balunovic, Luca Beurer-Kellner, Marc Fischer and Florian Tramèr. See the [upstream paper](https://arxiv.org/abs/2406.13352) and [license](LICENSE).
