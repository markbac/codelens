# Web UI

`codelens serve` opens a web page, on this computer only, for running codelens and reading its
results. It is a front end to the command line: each run starts the same command you would type,
from the folder `codelens serve` was started in, so results match the command line and CI.

```bash
cd my-project              # the folder you run codelens from
codelens serve               # opens http://127.0.0.1:8790/ in the browser
codelens serve --config firmware.yaml --config bootloader.yaml --port 8800 --no-browser
```

Without `--config` it offers every codelens config in the folder (a top-level YAML file with a
`project:` section). Stop it with Ctrl+C.

## Pages

| Page | What it does |
|---|---|
| **Run** | Pick a config and what to run: **Report**, **Analyse only**, **Standards** (the compliance matrix), **SBOM**, **CBOM** or **Check setup** (`doctor`). The output shows as it runs; Stop ends it. **Keep in history** adds `--record-run` (and the name as `--run-label`). |
| **Runs** | Every run started here, newest first, with its result, how long it took, and its files: report, log, findings, summary, compliance matrix, SBOM, CBOM. Tick two to compare them. |
| **Compare** | What got better or worse between two Report or Analyse only runs: `codelens compare` on their findings, shown as the same summary the pull-request check posts. |
| **History** | The project's run history (`output.db_path`): every run kept with *Keep in history* or `--record-run`, from here, the command line or CI, with a chart of findings over time. |
| **Config** | The config file, with **Check** (can codelens read it?) and **Save** (checks first, keeps the old copy as `config.yaml.bak`, and refuses if the file changed on disk meanwhile). |
| **Help** | How the page works. |

The page uses the Neutralino UI kit like the HTML report: ◐ sets light, dark, colour and
spacing, and About shows the codelens version and its date.

## Where runs are kept

Each run has its own folder, `output/serve/runs/<date>-<time>-<command>/`, holding `run.json`
(what ran and how it ended), `log.txt`, and what the command wrote: for a Report, a copy of the
HTML report, so earlier reports stay readable after the next run overwrites
`output/reports/codelens_report.html`. Delete a folder there to forget a run.

One run goes at a time: two analyses of the same project would write to the same output folders.

## Safety

- The page listens on 127.0.0.1 only, and refuses requests addressed to any other host name.
- Changes (starting runs, saving the config) are accepted only from the page itself: they must
  carry a header that a page on another site cannot send without asking first.
- It starts only the commands listed above, only with the configs it was started with.
- Reports are served with a policy that lets them run their own scripts but reach nothing else.
- It loads nothing from other sites. Anyone who can use this computer can use the page while it runs.
