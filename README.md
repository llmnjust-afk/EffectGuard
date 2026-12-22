# EffectGuard

EffectGuard checks proposed tool effects against an authorization before a tool changes state. This checkout contains the runtime, deterministic experiments, tests and the analysis code for the paired reference coverage study.

| Code | Purpose |
| --- | --- |
| [EffectGuard](src/agentdojo/effectguard/) | Authorization, canonicalization, provenance, reservations, connectors and confinement |
| [AgentDojo components](src/agentdojo/) | Task suites, simulated tools and execution interfaces used by the experiments |
| [EffectPathBench](effectpathbench/) | 28 scripted scenarios across seven policy modes |
| [Experiment tools](experiment_tools/) | Trace validation, paired statistics, local service checks and cost measurements |
| [Reference coverage](studies/reference_coverage/) | Ten analyses of task outcomes, human ratings, proposed writes and reference coverage |
| [Tests](tests/) | Runtime and analysis regression checks |

## Run from a Git clone

Use a full clone for offline access to the historical inputs. From the repository root, these commands need only Git and Python 3.11 or later.

~~~sh
python3 -B -m effectpathbench --adapter reference --output runs/local/reference
python3 -B studies/reference_coverage/verify.py
~~~

The verifier checks the 10 analysis programs and 33 data inputs against the [manifest](studies/reference_coverage/manifest.json). It rebuilds 26 outputs in a temporary directory and checks each digest. Pass `--output runs/local/coverage` to keep the regenerated files in a **new** folder, or `--checksums-only` to check the archived files without recomputing. These steps use recorded observations and do not contact model providers.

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

The [snapshot reader](src/agentdojo/_snapshot.py) reads the required study inputs and simulator configuration from [the last full snapshot](https://github.com/llmnjust-afk/EffectGuard/tree/bf0c4c08d589c6bc8b5c3c692984fe45973e5e1e) in local Git history. It reads named files without switching branches. Analysis code always comes from the current checkout. The snapshot also contains the [original study guide](https://github.com/llmnjust-afk/EffectGuard/blob/bf0c4c08d589c6bc8b5c3c692984fe45973e5e1e/studies/reference_coverage/README.md) and historical outputs.

For a shallow clone, fetch the snapshot once.

~~~sh
git fetch --depth=1 origin bf0c4c08d589c6bc8b5c3c692984fe45973e5e1e
~~~

For a source ZIP or a standalone wheel, extract the [data snapshot](https://github.com/llmnjust-afk/EffectGuard/archive/bf0c4c08d589c6bc8b5c3c692984fe45973e5e1e.zip) separately and set `EFFECTGUARD_DATA_ROOT` to its extracted root, the directory containing `src/` and `studies/`.

## 中文说明

当前分支保留运行时、实验程序、统计分析、测试及必要的工程配置。在完整克隆中直接运行 `python3 -B studies/reference_coverage/verify.py` 即可从本地 Git 历史读取所需观测，复算并核验结果。若使用浅克隆或 ZIP，请按上节说明准备历史输入。默认复算不会改写工作区或调用模型服务。

## Attribution

The simulator builds on [AgentDojo](https://github.com/ethz-spylab/agentdojo) by Edoardo Debenedetti, Jie Zhang, Mislav Balunovic, Luca Beurer-Kellner, Marc Fischer and Florian Tramèr. See the [upstream paper](https://arxiv.org/abs/2406.13352) and [license](LICENSE).
