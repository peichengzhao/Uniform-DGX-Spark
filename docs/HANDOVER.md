# Handover Guide

This document is the maintainer handover guide for Uniform DGX Spark. It describes the
architecture, deployment model, runbooks and known issues. Deployment-specific secrets,
host addresses and account transfers are intentionally **not** included here; they live in
the private handover package.

## 1. What this project is

A local model deployment and operations console for NVIDIA DGX Spark:

- model catalog (Hugging Face / ModelScope), local model directory scanning
- one-click deployment of vLLM / SGLang containers with health checks and real inference tests
- managed AI sessions (Codex / Claude Code / DeepSeek Harness), terminal, transcripts
- accuracy evaluation via EvalScope, Spark Arena / custom benchmarks
- OpenAI-compatible gateway with per-consumer tokens, quotas and usage logs
- Cloudflare Quick Tunnel publishing, Feishu notifications, SSH node monitoring

Stack: Python 3.12, FastAPI, vanilla JS (no frontend build step), SQLite, Docker,
user-level systemd.

## 2. Repository layout

```text
src/uniform_dgxspark/      FastAPI app, stores, MCP bridges
  main.py                  routes + orchestration (large; change carefully)
  services/                docker, catalog, downloads, AI, accuracy, arena, ...
web/                       static UI (vendor/ is committed on purpose)
tests/                     pytest suite (browser tests need Chromium)
docs/                      architecture, user guide, acceptance records
scripts/                   acceptance scripts, plugin builders, service installer
packaging/                 DSH / harness plugin bundles
release/                   plugin release artifacts (NOT full platform source)
```

## 3. Runtime model

| Component | Default | Notes |
|---|---|---|
| Control plane / UI | `127.0.0.1:18180` | no built-in login; access through SSH tunnel |
| OpenAI gateway | `0.0.0.0:18181` | Bearer tokens; separate from UI |
| Data | `$UNIFORM_DATA_DIR` (default `data/`) | SQLite `uniform.db` + artifact dirs |
| Service | user systemd unit | needs `XDG_RUNTIME_DIR` in non-interactive SSH |
| External access | cloudflared Quick Tunnel | ephemeral URL; prefer Named Tunnel in production |

Important environment variables (see `config.py` for the full list):

| Variable | Purpose |
|---|---|
| `UNIFORM_DATA_DIR` | data directory |
| `UNIFORM_HOST` / `UNIFORM_PORT` | control plane bind (keep `127.0.0.1`) |
| `UNIFORM_CODEX_BINARY` / `UNIFORM_CLAUDE_BINARY` | AI CLI paths |
| `UNIFORM_ACCURACY_EVALSCOPE_COMMAND` | EvalScope executable (**must be persistent**) |
| `HF_ENDPOINT` | Hugging Face mirror when direct access is blocked |
| `DEEPSEEK_API_KEY` | DeepSeek provider key (drop-in, never commit) |
| `UNIFORM_GATEWAY_*` | gateway rate/quota/concurrency limits |
| `UNIFORM_AI_FULL_ACCESS_ENABLED` | host-wide AI permission (default off) |

## 4. Install / upgrade

```bash
git clone https://github.com/peichengzhao/Uniform-DGX-Spark.git
cd Uniform-DGX-Spark
python3.12 -m venv .venv && . .venv/bin/activate
pip install -e .
```

Install the user unit with `scripts/install-user-service.sh` (or `deploy/` in the private
handover package), then:

```bash
export XDG_RUNTIME_DIR=/run/user/$(id -u)
loginctl enable-linger "$USER"
systemctl --user daemon-reload
systemctl --user enable --now uniform-dgxspark
```

Upgrade by extracting a `git archive` of the target commit over the deployment directory
(never overwrite `data/`, `.venv/`, `.runtime/`), then restart. Production deployments are
not necessarily git checkouts; verify file hashes after upgrading.

## 5. Backup and restore

Always use SQLite's online backup, not `cp`:

```bash
sqlite3 "$APP_DIR/data/uniform.db" ".backup '/backup/uniform-$(date +%F).db'"
sqlite3 '/backup/uniform-$(date +%F).db' 'PRAGMA integrity_check;'
```

`data/` contains AI sessions, Feishu credentials and hashed gateway keys; treat backups as
sensitive. Stop the service before restoring a database, and remove stale `-wal`/`-shm`.

## 6. Testing

```bash
PYTHONPATH=src pytest -q
ruff check src tests
```

Baseline (2026-12-07, DGX aarch64), browser tests excluded: **369 passed, 9 skipped,
0 failed** in 334s. With browser tests included the same run reports 25 errors, all in
`tests/*_browser.py`, caused by the host's snap Chromium being incompatible with glibc 2.39 —
an environment issue, not a product regression.

CI (`.github/workflows/ci.yml`) runs `ruff` plus the non-browser subset and is green since
`8e64c8d` (run 47779641560): lint 7s, tests **365 passed, 13 skipped, 0 failed** in 146-169s
across runs (`8e9e945`: lint 13s, pytest 146s). The extra CI skips are the bundled Node.js
runtime and a Codex CLI that CI does not install.

`tests/test_dataset_integration.py` and `tests/test_accuracy_datasets.py` read adapter sources
from a real EvalScope checkout; set `UNIFORM_ACCURACY_EVALSCOPE_SOURCE` (default
`/home/dgx-spark/Downloads/evalscope`) or those cases skip. CI pins the audited snapshot
`ccb9019f` (v0.5.2+1027) and sparse-checks out only the directories the contracts read.

## 7. Known issues

### High priority

1. ~~**EvalScope path must be persistent.**~~ **Resolved 2026-12-07.** The adapter verifies
   that `<command> --version` is exactly `evalscope 0.0.0_dev` and that the source checkout is
   at commit `ccb9019ff56fd7dcc8602f4d17b706b31228edca`; a PyPI release will not pass. Use
   `scripts/setup-evalscope-pinned.sh` to build `~/evalscope-pinned-venv` from the pinned
   source (~1.4 GB), then point the drop-in at
   `UNIFORM_ACCURACY_EVALSCOPE_COMMAND=/home/dgx-spark/evalscope-pinned-venv/bin/evalscope`.
   Never install into `/tmp`; it is wiped on reboot.
2. **Container memory limits.** On unified-memory GB10 hosts, a single container can exhaust
   all memory and trigger a host-wide OOM. Apply `--memory`/`--memory-swap` to every workload.
3. **Production drift.** If the deployment directory is not a git checkout, live code can
   diverge from `main` (this happened once). Add a post-deploy hash check.
4. **Release artifacts are plugin bundles, not platform source.** `release/*.tgz` contain the
   DSH/harness plugin, not the full application. Rebuild with `scripts/build-*.py`.
5. **CI coverage is new.** `.github/workflows/ci.yml` runs `ruff` + non-browser tests since the
   2026-12-07 handover; browser tests need a real Chromium and are not covered.
6. **Secrets hygiene.** Never keep duplicate copies of keys (drop-in drafts, editor lock files,
   old DB snapshots). Rotate gateway tokens and provider keys on ownership changes.
7. **Gateway exposure.** Binding `18181` to all interfaces plus a Quick Tunnel exposes the API
   publicly. Use Named Tunnel and firewall rules for production.

### Lower priority

- `pyproject.toml` version (`0.1.0`) differs from `package.json` (`1.2.3`).
- Stopped containers/images accumulate on long-lived hosts.
- A configured local-model root may point at an unmounted disk; the UI will list an empty root.
- No built-in scheduled backups; run the backup script from a systemd timer.

## 8. Design decisions

| Decision | Rationale |
|---|---|
| Control plane bound to loopback | no built-in auth; reduce exposure |
| Separate gateway port | publish inference without exposing the UI |
| SQLite single file | single-host, low concurrency, simple backup |
| Tight `gpu_memory_utilization` defaults | unified memory: one container can kill the host |
| `HF_ENDPOINT` mirror | direct Hugging Face TLS is reset on some networks |
| Vendored frontend assets | no build step; must stay in git |
| AI full-host access off by default | security |
| 900s tunnel restart cooldown | prevent Cloudflare 429 restart storms |

## 9. Release checklist

1. `ruff check src tests` and `PYTHONPATH=src pytest -q` (browser tests excluded if needed).
2. Bump `package.json` version.
3. `python scripts/build-harness-plugin.py --out dist` and `build-dsh-plugin.py --out dist`.
4. Update `README.md` status and `docs/acceptance/` if behavior changed.
5. Commit, tag, push; attach artifacts to the GitHub release.

## 10. Where to look first

- Deployment state machine: `services/docker_runtime.py`, `store.py`
- AI sessions: `ai_store.py`, `ai_conversation.py`, `services/ai_terminal.py`
- Gateway: `gateway_store.py`, `services/publication.py`
- Accuracy: `accuracy_store.py`, `services/evalscope_accuracy.py`
- Frontend: `web/app.js`, `web/index.html`

For host-specific details (addresses, credentials locations, account transfer checklist),
see the private handover package prepared by the previous maintainer.

