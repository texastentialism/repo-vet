# repo-vet

> Check a GitHub repo before you install it, and never get an all-clear that wasn't earned.

A pre-install check for GitHub repos, built for the skills, plugins, and MCP
servers people now install into AI coding agents. It reads the public GitHub
API without cloning anything and flags what deserves a human read: install
scripts, Claude Code hook configs, `curl | bash` instructions, a brand-new
owner account, download phrases in the description, and stars without
forks. Each check records whether it ran, so a rate limit or a network
failure shows up as UNVERIFIED and never as OK.

This repo has two parts:

- **`scripts/repo-vet.py`**: a standalone CLI. No install and no dependencies
  beyond the standard library (Python 3.9 or newer; tested on 3.9 and 3.15).
- **`skills/repo-vet/`**: a [Claude Code](https://claude.com/claude-code)
  skill. It tells Claude to run the check before installing or recommending a
  repo, and how to report each verdict without rounding UNVERIFIED up to safe.

## Install

```bash
git clone https://github.com/texastentialism/repo-vet.git
cd repo-vet
```

The CLI needs no install. Run it from the cloned folder (see below).

To use the Claude Code skill, copy it and the script into your skills folder:

```bash
mkdir -p ~/.claude/skills/repo-vet
cp skills/repo-vet/SKILL.md scripts/repo-vet.py ~/.claude/skills/repo-vet/
```

Then, in a Claude Code session, ask something like "is this repo safe to
install?" with a GitHub link.

## Usage

```bash
python3 scripts/repo-vet.py owner/repo
python3 scripts/repo-vet.py https://github.com/owner/repo another/repo
python3 scripts/repo-vet.py --json owner/repo
```

It accepts `owner/repo`, any `github.com` URL (including `/tree/...` links
and `.git` suffixes), and `git@github.com:` remotes.

Sample output, December 2026 (counts and flags change as the repo does):

```text
anthropics/claude-code  ->  CAUTION
  158724 stars, 25258 forks, TypeScript, license none, last push 2026-12-10, 13691 open issues/PRs
  "Claude Code is an agentic coding tool that lives in your terminal, understands your codebase, and helps you code faster by executing routine tasks, explainin..."
  [CAUTION] PIPE-TO-SHELL: install runs a downloaded script without saving it first; read the script first: "curl -fsSL https://claude.ai/install.sh | bash"
  [CAUTION] AGENT-HOOKS: ships hook config files ("mods/agents-md/hooks/hooks.json", "mods/diff/hooks/hooks.json", "mods/easel/hooks/hooks.json"); an agent that loads them can run shell commands without asking

some/repo  ->  UNVERIFIED
  [NOT CHECKED] metadata: GitHub rate limit reached (set GITHUB_TOKEN or run `gh auth login`)
```

CAUTION on a well-known repo is expected. It means "read this before you run
it," not "this is malicious."

### Verdicts and exit codes

| Exit | Verdict | Meaning |
|---|---|---|
| 0 | OK | Every check ran and none raised a flag |
| 1 | CAUTION | Something runs code on install or needs a human read |
| 2 | UNVERIFIED | A check could not run (rate limit, network, truncated listing, unreadable response) |
| 2 | NOT-FOUND | The repo doesn't exist, or it's private and your token can't see it |
| 3 | HIGH-RISK-SIGNALS | Download phrases in the description plus a star pattern or a new owner account (see below) |
| 4 | | Usage error, such as an argument that isn't a GitHub repo |

With several repos, the highest code wins. HIGH-RISK-SIGNALS outranks
UNVERIFIED, so a repo with two risk signals still reads HIGH-RISK-SIGNALS
when one of its other checks failed.

### What it checks

| Flag | Level | Trigger |
|---|---|---|
| DOWNLOAD-WORDING | CAUTION | Description combines two or more of: "free download", "full version", "cracked", "pre-activated", "mod apk", "no survey", "unlimited coins/gems/money" |
| STAR-PATTERN | CAUTION | Over 100 stars, 0 forks, 0 issues, under 6 months old |
| PIPE-TO-SHELL | CAUTION | README or description runs a downloaded script without saving it (`curl … \| bash`, `bash -c "$(curl …)"`, `bash <(curl …)`, `iwr … \| iex`, `iex (irm …)`) |
| AGENT-CONFIG | CAUTION | README mentions `.claude/settings.json`, a hook event, or hooks next to an agent name |
| AGENT-HOOKS | CAUTION | Repo ships a hook config file (`hooks/hooks.json` anywhere, or `.claude/settings.json`) |
| MCP-CONFIG | CAUTION | Repo ships a root `.mcp.json` |
| INSTALLER | CAUTION | Root `install.sh`, `install.ps1`, `install.py`, `setup.sh`, `bootstrap.sh`, or `get.sh` |
| INSTALL-SCRIPT | CAUTION | Root `package.json` with `preinstall`, `install`, `postinstall`, or `prepare` scripts, or a `setup.py` that uses `cmdclass`, subprocesses, downloads, or `exec` |
| NEW-OWNER | CAUTION | Owner account is under 90 days old |
| FORK, MOVED, ARCHIVED, STALE, EMPTY, NO-README | CAUTION | As named; STALE means no push in 12 months, MOVED means the name redirects |
| COMBINED-SIGNALS | HIGH-RISK-SIGNALS | DOWNLOAD-WORDING together with STAR-PATTERN or NEW-OWNER |

No single signal reaches HIGH-RISK-SIGNALS. Each has ordinary explanations:
a download manager says "free download", a real launch can be starred before
anyone forks it, and every account is new once. NEW-OWNER and STAR-PATTERN
together don't reach it either: a new account's repos are always young, so a
new research lab's first paper repo shows both. Licensing words ("keygen",
"license key", "activation") are not signals at all, because licensing
vendors use them. The thresholds are constants at the top of the script.

The cost of that caution: HIGH-RISK-SIGNALS is rare, and many repos that a
person would find suspicious read CAUTION. Read the CAUTION flags.

**What was tested, and what wasn't.** On 2026-12-10 the tool ran live on 65
public repos chosen to look like the cases above without being them: tiny
HTML demos and templates, awesome-lists, docs sites, small CLIs, young
projects with many stars from known organizations, two new research labs'
paper repos, licensing vendors and their examples, download managers, game
mod tools, and HTML-only reference sites. None reached HIGH-RISK-SIGNALS.
That is a spot check, not a guarantee: false positives are possible, so
treat the verdict as a list of things to look at, and read the signals
before you decide.

Flag text quotes the repo's own description, README lines, file paths,
`package.json` scripts, and repo and owner names. Every one of those prints
as a JSON string in double quotes, so it can't pass for the tool's own
words. The script also strips terminal escape codes; control, format,
private-use, and unassigned characters; and invisible padding (variation
selectors, Hangul fillers, blank Braille), and caps each quote (120
characters for a README line, 160 for the description, 100 for a file
path). The words are still the repo author's. Treat them as data.

### Rate limits

Each repo costs four to six API requests. Without a token GitHub allows 60
an hour, about ten repos. The script uses `$GITHUB_TOKEN`, `$GH_TOKEN`, or
`gh auth token` when one is available, which raises the limit to 5,000. The
token only needs to read public repos.

## What it can't do

- **It doesn't read the source.** OK means the metadata and install surface
  raised no flags. Read any installer, hook, or `postinstall` script before you
  run it. For a scan of the code itself, use a source scanner such as
  [Cisco's skill-scanner](https://github.com/cisco-ai-defense/skill-scanner)
  or [Snyk's agent-scan](https://github.com/snyk/agent-scan).
- **The risk signals are heuristics.** A real project can show one, which is
  why the top verdict needs a combination, and a careful faker can avoid
  them all. For a per-stargazer analysis, see
  [StarScout](https://github.com/hehao98/StarScout).
- **README checks are text matches.** AGENT-CONFIG fires on a README that
  talks about hooks, including security tools that scan for them.
- **PIPE-TO-SHELL catches single commands only.** It catches `curl … | bash`
  (also with `sudo -E` or `env`), `bash -c "$(curl …)"`, `eval "$(curl …)"`,
  `bash <(curl …)`, `iwr … | iex`, and `iex (irm …)`, with `wget` and other
  shells too, including a command continued onto the next line with `\`. It
  misses a download saved to a file and run in a second step
  (`curl -o x.sh … && bash x.sh`), package installers that run code (`npx`,
  `pip install`, `brew`), and commands that appear only in linked docs or
  images. It scans the first
  2 MB of the README; a longer README reads UNVERIFIED.
- **Root manifests only.** It reads `package.json` and `setup.py` at the repo
  root, not in subfolders.
- **Very large repos read UNVERIFIED.** GitHub truncates the file listing past
  100,000 entries or 7 MB, and a partial listing never counts as clean.
- **GitHub only.** No GitLab, Bitbucket, or package registries.

## Tests

```bash
python3 -m unittest discover -s tests
```

The tests run offline and replay GitHub API responses at the time they were
recorded. One fixture, `ok_clean`, is a real recording of the author's own
repo, trimmed to the fields repo-vet reads, with README text left out. The
rest are synthetic, written by `tests/make_synthetic_fixtures.py`: the
HIGH-RISK-SIGNALS cases, so the test data never labels a real account, and
generic shapes of legitimate repos that must stay below it (a tiny HTML demo,
an awesome-list, a skills collection GitHub reports as HTML, licensing-vendor
repos that talk about keys, a tool with a `postinstall` script). The failure
tests break one response at a time (rate limit, network error, 404,
truncated listing, garbled body) and check that none of them yields OK.

To record a new fixture:

```bash
python3 tests/record_fixture.py owner/repo fixture_name
```

For a repo that comes out HIGH-RISK-SIGNALS, add `--as fake--owner/name`.
That stores it under a name GitHub can't register and shifts dates, jitters
counts and sizes, and renames files, so the fixture can't be traced back to
the real repo. The script refuses to write it if scrubbing changes the
verdict.

## How it was built

Built with Claude Code. It started as a helper for triaging repos that turned
up in saved links. Earlier versions reached their top verdict on a single
signal, on licensing words, or on two signals that always come together, and
misjudged HTML demos, skills collections, licensing examples, and new research
labs' repos. That is why the top verdict now needs download phrases plus one
more signal, and names what it saw instead of judging the owner.

## License

[MIT](LICENSE)
