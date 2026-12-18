# densityrouter

densityrouter by Density Systems (densitysystems.tech)

Licensed under the Apache License, Version 2.0 (see `LICENSE` and `NOTICE`).

densityrouter picks which AI coding CLI should run a markdown job, checks that the job is approved, and stays offline until you turn live mode on.

The three CLIs in the example config are `grok` (`grok-build`), `cursor-agent` (`cursor`), and `agy` (`agy-gemini`). Python 3 and the standard library are enough. There is no `pip install`.

## Install

```bash
git clone https://github.com/DensitySystems/densityrouter.git
cd densityrouter
cp densityrouter.config.example densityrouter.config
```

Open `densityrouter.config` and replace every `<...>` value. The file is git-ignored. Do not put tokens, passwords, or API keys in it. Each CLI keeps its own login.

You need:

- Python 3 on Linux. Usage reads use a pseudo-terminal and `/proc`.
- Each CLI installed and already logged in as the user that will run the router. The router does not install a CLI or log in for you.
- `ssh` only if a harness has `run_host.mode` set to `ssh`.

Set `bin` to the real path of each CLI you will use. A missing binary is reported as `failed_hold:not_installed` and the router moves to the next harness.

## First run, offline

This makes no CLI call.

```bash
mkdir -p state ledger packets
printf '# PACKET: hello\n\nObjective: Read README.md and reply with a 3-line summary. Read-only: do not edit any file.\n' > packets/PACKET-hello.md
S=$(sha256sum packets/PACKET-hello.md | cut -c1-12)
printf '| 1 | GO | PACKET-hello.md %s |\n' "$S" > ledger/GO-LEDGER.md
printf 'hello\tpackets/PACKET-hello.md\n' > ledger/RUNS.tsv
python3 dispatcher.py dispatch packets/PACKET-hello.md --dry-run
```

Exit 0 and a status of `WOULD DISPATCH (dry-run, nothing sent)` means the GO line, the RUNS row, and a ranked harness all matched. Before any usage snapshot exists it also prints `PHASE 1: no usage snapshots -> routing by ability alone (U=0.3 neutral default, CA L2)`. This sample is `research`, and with the example ability scores `agy-gemini` ranks first. Exit 2 is `HOLD`: a check failed and nothing was sent. Editing the packet changes its sha12, so write the GO line again.

`dispatch` without `--dry-run` is refused. The command that can send is `live`, and it stays off until you enable it.

## Choose a harness and a difficulty

Put these on their own lines in the packet. A bullet, a heading, or the same words inside the `Objective:` line are not read as a choice.

```markdown
Harness: cursor
Difficulty: low
```

`Harness:` and `Model:` are the same field. The value is one of `grok-build`, `cursor`, or `agy-gemini`. `Effort:` and `Difficulty:` are the same field. The first line of each pair wins.

With no harness line, the router scores the packet and takes the high score. The score is `A^0.6 × U^0.4 × H`. A manual harness that is actually ranked moves to the front. The score numbers stay the same. An unknown name does not.

With no difficulty line, two distinct file paths in the objective store `medium`, a Boundaries or Gates section that still states a requirement stores `medium`, and both store `high`. Otherwise no word is stored.

On the shipped `density` profile that word is sent:

- `grok --effort <word> -p <packet>`
- `agy --effort <word> -p <packet>` only for `low`, `medium`, `high`, `xhigh`, or `max`
- `cursor-agent` has no effort flag, so the word is stored and not sent

A yellow or orange allowance removes the word before send. `clutch`, `nidhi-shared`, `nourhelmi`, and a custom profile do not send it.

## Turn live on

Default is off. A dry run and a live run with the switch off make no call.

```bash
DISPATCH_LIVE=1 python3 dispatcher.py live packets/PACKET-hello.md
```

Or create `state/LIVE` and run `python3 dispatcher.py live packets/PACKET-hello.md`. Remove that file to turn it off. If `DISPATCH_LIVE=1` is set in the environment, unsetting the variable is what turns it off.

Stop everything with a KILL file at `state/KILL`, or at `$DISPATCH_KILL` when that variable is set.

## Tests

```bash
python3 -m unittest discover -s tests
```

The tests point every CLI bin at a path that does not exist. They do not call grok, cursor-agent, or agy.

## Core-A on the home network

The panel listens on localhost port 8941 and on no other address. Core-A reaches it through an SSH reverse tunnel on the existing `core-a-vlan` path. The tunnel listens only on Core-A's loopback, so the URL on Core-A is `http://localhost:8941/`. There is no login on this path while the panel is mid-dev.

`GatewayPorts` stays `no`. `ExitOnForwardFailure` is `yes`. The tunnel is not configured to listen on a wildcard address, an IPv6 unspecified address, a Tailscale address, or any public address.

The user service `densityrouter-panel-core-a.service` runs this tunnel from this repo and restarts it on failure. Start it by hand with `scripts/panel-core-a-tunnel.sh on` from this repo. The panel process itself stays on localhost.

Turn that access off with one command:

```bash
scripts/panel-core-a-tunnel.sh off
```

A login goes back on before the panel is ever exposed beyond the home network.

## Permissions

Permission sets are `permissions.json`, kept beside `densityrouter.config`. Keys for those sets are `DENSITYROUTER_KEY_<SET>` lines in `.env` in that same directory. Copy the examples and restrict the key file:

```bash
cp permissions.example.json permissions.json
cp .env.example .env
chmod 0600 .env
```

Generate each value locally. The command is in `.env.example`. `dispatch`, `live`, and `events.py emit` read `DENSITYROUTER_KEY` once and call the check. No key and no permissions file use the built-in `local` set: `dispatch.dry`, `ledger.read`, and `status.read` only, so the hello dry-run still exits 0. A permissions file uses that file's `local` set when no key is set. `.env` must be mode `0600`. Do not commit `.env` or `permissions.json`.

## Where to read next

`USAGE.md` is the operator reference: gates, effort, zones, and the environment variables. `docs/TERMINOLOGY.md` is the word list. `docs/leaves/` is an older review snapshot. When a leaf disagrees with this page or with `USAGE.md`, follow this page and `USAGE.md`.

Adding a fourth CLI is not config alone. A new `/usage` screen needs a parser in `usage_layer.py`. The three shipped CLIs still have named paths in `harness_call.py`.
