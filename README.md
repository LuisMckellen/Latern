# Lantern

Lantern watches a few sources, keeps the evidence for what it saw, and tells you only what the evidence supports. No evidence, no claim.

**Status:** v1 "Watch" is being built on `work/lantern-v1`: fetchers, recipes, the store, the scheduler, the morning brief, the Monday digest, the weekly report and an API exist, and new alerts are pushed to the hub on `127.0.0.1:8100` with a reply token (the hub side is not built yet).

## Run

    python -m lantern run [name ...]    one pass: the recipes that are due, or the named ones now
    python -m lantern watch             a pass every minute until Ctrl-C or SIGTERM
    python -m lantern serve [--port N]  the API on 127.0.0.1:8500 (never another address): reads, and `POST /reactions` for a pushed alert's reply
    python -m lantern brief [--date YYYY-MM-DD]   write the morning brief
    python -m lantern digest [--date YYYY-MM-DD]  write the Monday digest: the week's papers by ML / Security / Maths, one sentence of each abstract, your Eule notes beside them
    python -m lantern report [--date YYYY-MM-DD]  the week's numbers: pushes against the limit of 21, misses, evidence coverage, and per recipe the reactions and the useful rate with its 95 % Wilson interval
    python -m lantern audit FOLDER...   list the numbers in each folder's README that have no results file linked beside them; the new ones are queued as alerts

At most 3 alerts a day are queued for push; the rest are kept for the brief.

## Where things live

Home is `$LANTERN_HOME`, or `~/.lantern` if that is not set.

- `lantern.db`: the store (evidence is append-only). It is 0600; an older file that others could read is set to 0600 on open, with one log line
- `recipes/`: one YAML file per recipe
- `briefs/`: the morning brief files
- `digests/`: the Monday digest files (`<date>.md`). Eule is asked read only on `127.0.0.1:<eule_port>` (default 8600), 3 seconds in all; if it is off or slow the digest still writes and says `Eule: not checked`
- `config.yaml`: optional settings (`seen_title_threshold`, `commands`, `file_roots`, `eule_port`)
- `hmac.key`: the reply key (0600, made on first use; never leaves this folder)
- `lantern.db.push.lock`: keeps two passes from pushing the same alert (the folder is 0700, the database 0600)

## Sources and the web

Every page, feed or API answer goes through one fetch gateway that obeys `robots.txt` (a `robots.txt` it cannot read in full is a refusal, never a bypass) and caps the body at 2 MB.

- A gzip answer is decoded under that same 2 MB cap, so a small gzip bomb ends as a stored "too large" no-data row. Any other `Content-Encoding` is refused.
- `github_releases` reads `https://api.github.com/repos/<owner>/<name>/releases?per_page=5` (JSON, no login, 60 requests an hour per address): a draft is skipped and a pre-release says so in its title. `github_tags` reads `/tags?per_page=100` for a repo that publishes tags and no releases (CPython). Both need `allow: [api.github.com]`. GitHub's own `.atom` feeds are not used: its `robots.txt` refuses them to crawlers, and the API has none.

## API

`python -m lantern serve` answers on `127.0.0.1:8500` only. `GET /status` lists the recipes, the counts, the last run of each recipe and `failing`: the recipes whose newest evidence is a "no data" row, each with its stored reason. `GET /alerts` lists the alerts newest first; `GET /evidence/<id>` gives one evidence row (url, value, excerpt, hash). `POST /reactions` takes a pushed alert's reply and refuses any request that carries an `Origin` header.

## Journeys

The journeys (`~/CLAUDE/projects/lantern/journeys/lantern-v1.yaml`) run on a stack from `tests/kit/serve_lantern.py`: the real API and the recipes that ship, on a free loopback port, with a fake clock, a stub transport that answers only what a step serves from `tests/fixtures/recipes/`, a recording stand-in for the hub and a loopback stand-in for Eule. From the worktree:

    PYTHONPATH=~/hub ~/hub/.venv/bin/python -m harness journeys ~/CLAUDE/projects/lantern/journeys/lantern-v1.yaml

Journeys 5 (the phone), 7 (14 days unattended) and 8 (the live web) are manual steps and are not counted as passed. The fixtures are hand-made; none was recorded from a live site.
