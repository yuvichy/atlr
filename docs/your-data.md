# Your own data

The code repository holds no real research data: no source registry, catalogue, acceptance list or roster, and its tests use invented people and programs only. The data files live in a separate folder, its own (private) git repository:

| file | what |
| --- | --- |
| `sources.toml` | the source registry: directories and program pages to read (schema in [`demo/sources.toml`](../demo/sources.toml)) |
| `opportunities.toml` | the curated catalogue (schema in [`demo/opportunities.toml`](../demo/opportunities.toml)) |
| `known.toml` | the acceptance list `atlr check` verifies (schema in [`demo/known.toml`](../demo/known.toml)) |
| `approvals.toml` | `robots_override = ["source name", ...]`: the only sources that may skip robots.txt (each also needs its name and URL digest, `override_digest`, in `APPROVED_OVERRIDE_DIGESTS` in `collectors/public.py`) |
| `rosters/` | people lists captured by hand (`adapter = "manual_roster"`) |

`atlr` looks for that folder in this order: `$ATELIER_DATA`, then `private-data/` inside the repository (gitignored), then the repository root, then the demo in `demo/`. Generated data stays in `data/` and personal settings in `local/` either way.

```sh
git clone <your private data repo> private-data   # or: export ATELIER_DATA=~/my-atlr-data
```

```sh
uv run atlr install       # LaunchAgents: keep the server running, refresh daily
app/macos/build.sh        # build atlr.app with swiftc and install it to ~/Applications
```

`atlr uninstall` unloads both agents and removes only the files it wrote.

## Settings and commands

```sh
mkdir -p local
cp profile.example.toml   local/profile.toml     # fields and OpenAlex topics
cp fit.example.toml       local/fit.toml         # fallback interest tiers
cp recommend.example.toml local/recommend.toml   # To do recommendation rules
cp models.example.toml    local/models.toml      # optional: the model per AI step

uv run atlr run           # collect, rank and open the site (--no-ai skips every model call)
uv run atlr me evidence   # evidence-rate people 1-5
uv run atlr serve         # serve on http://127.0.0.1:8765 with saved tracking
```

Without your own data the commands run on the invented demo data in [`demo/`](../demo) and say so. The first run then copies the example profile to `local/profile.toml`. Its sources are invented and answer nothing, so what it lists comes from the public feeds that need no setup.

The first full run reads many pages at a polite rate; later runs reuse cached profiles. `uv run atlr --help` lists the other commands, including `labcrawl`, `confirm`, `contacts`, `health`, `check` and `calendar`. A free [OpenAlex](https://openalex.org) API key in `local/openalex_key` (`chmod 600`) raises the daily budget.

Interest areas, the rating rubric, tracking and uploaded materials all live in `local/`, which is gitignored. Nothing personal is committed.

## Testing

```sh
uv run playwright install chromium    # once, for the browser tests
uv run ruff check . && uv run ruff format --check . && uv run mypy src && uv run pytest -q
app/macos/test.sh                     # Swift logic tests
```

Every run measures line coverage through `pytest-cov` and fails below 100% (`--cov-fail-under=100` in `pyproject.toml`). Browser tests are marked `browser` and skip themselves if Chromium cannot start; CI checks that it starts first, so they cannot skip silently there.
