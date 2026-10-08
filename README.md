# Safe, Persistent, and Evolving Agent Harness for Understanding Partially Observable Worlds

This is the official code repository for **Safe, Persistent, and Evolving Agent Harness for Understanding Partially Observable Worlds**.

---

## 1. Environment Setup

```bash
conda create -n eledger python=3.12
conda activate eledger
pip install -r requirements.txt
```

ScienceWorld needs Java 17+ on `PATH` (`conda install -c conda-forge openjdk=17`).

World of Workflows also needs a ServiceNow instance. Copy the template and fill in the instance URL and credentials:

```bash
cp environment/wow/.env.example environment/wow/.env
```

Instance setup scripts are in `environment/wow/setup/` and `python -m environment.wow.wow_bench.install`.

### LLM API Configuration

Copy the template and fill in any OpenAI-compatible endpoint:

```bash
cp configs/api.example.yaml configs/api.yaml
```

```yaml
model: "your-model-name"
base_url: "https://your-endpoint.example/v1"
api_key: "your-api-key"
```

`--model`, `--base-url`, and `--api-key` override this file. The model name is sent as given.

---

## 2. Running

Run from the repository root. Global options, including `--harness`, go before the subcommand. Omit `--harness` to use the initial harness.

```bash
python -m environment.scienceworld.run run --split test
python -m environment.scienceworld.run \
    --harness log/scienceworld/<model>/evolution/round-1/harness run --split test
```

Splits are `train` / `dev` / `test` on ScienceWorld, and `train` / `valid` / `test` on DiscoveryWorld and World of Workflows. The step limit is 50 on all three benchmarks.

Evolve a harness from saved records, then pass that directory to `--harness`:

```bash
python -m environment.scienceworld.run evolve \
    --records log/scienceworld/<model>/train --round-name round-1 --keep-task-prompts
```

World of Workflows keeps one task layer per task. `merge` combines the chosen layers; pass that harness to the test run.

```bash
python -m environment.wow.run --tasks task1 \
    --harness log/wow/<model>/evolution/round-1/tasks/task1 \
    run --split valid --run-name valid-r1-task1
python -m environment.wow.run merge \
    --layers log/wow/<model>/evolution/round-1/tasks/task1 \
             log/wow/<model>/evolution/round-2/tasks/task3 \
    --round-name selected
python -m environment.wow.run \
    --harness log/wow/<model>/evolution/selected/harness run --split test
```
