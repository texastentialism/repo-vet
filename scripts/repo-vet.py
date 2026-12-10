#!/usr/bin/env python3
"""repo-vet: check a GitHub repo before you clone or install it.

Reads the public GitHub API (no clone) and flags what deserves a human read:
install scripts, agent hooks, pipe-to-shell instructions, a brand-new owner
account, download phrases in the description, stars without forks, and
abandoned code.

Verdicts and exit codes (with several repos, the highest code wins):
    0  OK          every check ran and none raised a flag
    1  CAUTION     something needs a human read first
    2  UNVERIFIED  a check could not run (rate limit, network, partial data),
                   or the repo was not found; nothing is vouched for
    3  HIGH-RISK-SIGNALS  download phrases plus a star pattern or a new owner
    4  usage error

Usage:
    repo-vet.py owner/repo [owner/repo ...]
    repo-vet.py https://github.com/owner/repo
    repo-vet.py --json owner/repo

Uses $GITHUB_TOKEN, $GH_TOKEN, or `gh auth token` when available. Each repo
costs four to six requests; without a token GitHub allows 60 an hour.
"""
import argparse
import datetime
import json
import os
import re
import subprocess
import sys
import unicodedata
import urllib.error
import urllib.parse
import urllib.request

API = "https://api.github.com"
USER_AGENT = "repo-vet (+https://github.com/texastentialism/repo-vet)"
OWNER = r"[A-Za-z0-9_-]+"  # GitHub account names never contain dots
NAME = r"[A-Za-z0-9_.-]+"

EXIT = {"OK": 0, "CAUTION": 1, "UNVERIFIED": 2, "NOT-FOUND": 2, "HIGH-RISK-SIGNALS": 3}
USAGE_ERROR = 4
TOP = "HIGH-RISK-SIGNALS"

# Thresholds
ABANDONED_MONTHS = 12
NEW_OWNER_DAYS = 90
STAR_PATTERN_MIN_STARS = 100
STAR_PATTERN_MAX_AGE_MONTHS = 6
README_LIMIT = 2_000_000  # scanned in full up to here; a longer README reads as partial
MAX_BODY = 64_000_000  # a truncated recursive tree listing can pass 20 MB

# npm runs these automatically on `npm install` (and `prepare` on git installs).
NPM_LIFECYCLE = ("preinstall", "install", "postinstall", "preprepare", "prepare", "postprepare")
SETUP_PY_RISK = re.compile(
    r"\b(cmdclass|subprocess|os\.system|os\.popen|urlopen|urllib\.request|requests\.(get|post)"
    r"|exec\(|eval\(|base64\.b64decode)", re.I)
# Install commands that run a downloaded script without saving it first.
# Every gap is capped at 200 characters, so one long line can't stall the scan.
_SHELL = r"(?:ba|z|da|k)?sh|python3?|perl|ruby|node"
_FETCH = r"(?:curl|wget)\b"
_PS_FETCH = r"(?:iwr|irm|Invoke-WebRequest|Invoke-RestMethod|\(?\s*New-Object\s+[\w.]*WebClient\)?)"
PIPE_TO_SHELL = re.compile(
    # curl ... | bash / | sudo -E bash - / | env X=1 sh
    rf"\b{_FETCH}\s[^\n|]{{0,200}}\|\s*(?:sudo(?:\s+-\S+)*\s+|env\s+)?(?:\w+=\S*\s+)*(?:{_SHELL})\b"
    # bash -c "$(curl ...)" / eval "$(wget ...)"
    rf"|\b(?:(?:{_SHELL})\s+-c|eval)\s+[\"']?\$\(\s*{_FETCH}"
    # bash <(curl ...) / source <(curl ...)
    rf"|\b(?:(?:{_SHELL})|source)\s+<\(\s*{_FETCH}"
    # iwr ... | iex
    rf"|\b{_PS_FETCH}[\s.)][^\n|]{{0,200}}\|\s*(?:iex|Invoke-Expression)\b"
    # iex (irm ...) / iex ((New-Object Net.WebClient).DownloadString(...))
    rf"|\b(?:iex|Invoke-Expression)\s*\(+\s*{_PS_FETCH}", re.I)
# README text about an AI agent's own settings or hooks. "hooks" alone is too
# common (React, git), so it needs an agent name close by.
AGENT_CONFIG = re.compile(
    r"\.claude[/\\]settings(\.local)?\.json"
    r"|\b(PreToolUse|PostToolUse|SessionStart|UserPromptSubmit|PreCompact)\b"
    r"|\b(claude|codex|cursor|gemini)\b[^\n]{0,30}\bhooks?\b"
    r"|\bhooks?\b[^\n]{0,30}\b(claude|codex|cursor|gemini)\b", re.I)
ROOT_INSTALLERS = {"install.sh", "install.ps1", "install.py", "setup.sh", "bootstrap.sh", "get.sh"}
# Phrases from pirated-software listings. Any one of them has ordinary uses
# (a download manager says "free download", a licensing vendor talks about
# keys), so the signal needs two different phrases in the same description.
DOWNLOAD_PHRASES = re.compile(
    r"\b(free\s+download|full\s+version|cracked|pre-?activated|mod\s+apk|no\s+survey"
    r"|unlimited\s+(?:coins|gems|money))\b", re.I)
DOWNLOAD_PHRASES_NEEDED = 2


# ---------------------------------------------------------------- HTTP

class Response:
    def __init__(self, status=None, body=None, error=None, rate_limited=False):
        self.status, self.body, self.error, self.rate_limited = status, body, error, rate_limited
        self.truncated = False

    @property
    def ok(self):
        return self.status == 200 and self.body is not None

    def json(self):
        try:
            return json.loads(self.body)
        except (TypeError, ValueError):
            return None

    def why(self):
        if self.rate_limited:
            return "GitHub rate limit reached (set GITHUB_TOKEN or run `gh auth login`)"
        if self.error:
            return f"network error: {self.error}"
        if self.status == 401:
            return "GitHub rejected the token (HTTP 401); fix or unset GITHUB_TOKEN"
        return f"GitHub API returned HTTP {self.status}"


class GitHub:
    """Minimal GitHub REST client. Tests swap in a fake with the same get()."""

    def __init__(self, token=None, timeout=15):
        self.token, self.timeout = token, timeout

    def get(self, path, raw=False):
        req = urllib.request.Request(API + path, headers={
            "User-Agent": USER_AGENT,
            "Accept": "application/vnd.github.raw" if raw else "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        })
        if self.token:
            req.add_header("Authorization", f"Bearer {self.token}")
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                data = r.read(MAX_BODY + 1)
                resp = Response(r.status, data[:MAX_BODY].decode("utf-8", "replace"))
                resp.truncated = len(data) > MAX_BODY
                return resp
        except urllib.error.HTTPError as e:
            body = e.read().decode("utf-8", "replace") if e.fp else ""
            limited = (e.code == 429 or (e.code == 403 and (
                e.headers.get("X-RateLimit-Remaining") == "0" or "rate limit" in body.lower())))
            return Response(e.code, None, rate_limited=limited)
        except Exception as e:  # URLError, timeout, connection reset, bad TLS
            return Response(None, None, error=f"{type(e).__name__}: {e}")


def find_token():
    for var in ("GITHUB_TOKEN", "GH_TOKEN"):
        if os.environ.get(var):
            return os.environ[var]
    try:
        t = subprocess.run(["gh", "auth", "token"], capture_output=True, text=True, timeout=5)
        if t.returncode == 0 and t.stdout.strip():
            return t.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        pass
    return None


# ---------------------------------------------------------------- input

def parse_slug(text):
    """Return 'owner/repo' from a slug or GitHub URL, or None if it isn't one."""
    s = text.strip()
    m = (re.match(rf"^(?:https?://)?(?:www\.)?github\.com/({OWNER})/({NAME})(?:[/?#].*)?$", s)
         or re.match(rf"^git@github\.com:({OWNER})/({NAME})$", s)
         or re.match(rf"^({OWNER})/({NAME})/?$", s))
    if not m:
        return None
    owner, repo = m.group(1), m.group(2)
    if repo.endswith(".git"):
        repo = repo[:-4]
    if not repo or repo in (".", ".."):
        return None
    return f"{owner}/{repo}"


# ---------------------------------------------------------------- checks

def parse_time(iso):
    try:
        return datetime.datetime.fromisoformat(iso.replace("Z", "+00:00"))
    except (AttributeError, ValueError):
        return None


def months_between(then, now):
    return (now - then).days / 30.44


def months_text(months):
    n = round(months)
    return f"{n} month" if n == 1 else f"{n} months"


# Everything printed from a repo (description, README lines, file names) is
# untrusted: it may carry terminal escape codes or text aimed at an AI reader.
ANSI = re.compile(r"\x1b(\[[0-?]*[ -/]*[@-~]|\][^\x07\x1b]*(\x07|\x1b\\)?|[@-Z\\-_])")
SNIPPET_LIMIT = 120
DESCRIPTION_LIMIT = 160
MESSAGE_LIMIT = 500


# Characters that render as nothing (or as blank space) but aren't in the
# Cc/Cf categories: variation selectors, which can smuggle hidden bytes after
# an emoji; the combining grapheme joiner; Mongolian free variation selectors;
# Khmer inherent vowels; Hangul fillers; and the blank Braille pattern.
INVISIBLE = re.compile(
    "[\ufe00-\ufe0f\U000e0100-\U000e01ef\u034f\u180b-\u180f\u17b4\u17b5"
    "\u115f\u1160\u3164\uffa0\u2800]")


def clean(text, limit=None):
    """One printable line: no escape sequences, control/format characters, or
    invisible padding, capped with '...'."""
    text = INVISIBLE.sub(" ", ANSI.sub("", str(text)))
    # Cc control, Cf format, Co private use, Cs surrogates, Cn unassigned.
    text = "".join(" " if unicodedata.category(c) in ("Cc", "Cf", "Co", "Cs", "Cn", "Zl", "Zp") else c
                   for c in text)
    text = re.sub(r"\s+", " ", text).strip()
    if limit and len(text) > limit:
        text = text[:limit - 3].rstrip() + "..."
    return text


def quoted(text, limit):
    """Untrusted text as a JSON string, so it can't pass for the tool's own words."""
    return json.dumps(clean(text, limit), ensure_ascii=False)


def flag(flags, level, code, message):
    flags.append({"level": level, "code": code, "message": clean(message, MESSAGE_LIMIT)})


def snippet(text, match, pad=40):
    """The matched text with a little context, kept on one line."""
    line_start = text.rfind("\n", 0, match.start()) + 1
    line_end = text.find("\n", match.end())
    line_end = len(text) if line_end == -1 else line_end
    start, end = max(line_start, match.start() - pad), min(line_end, match.end() + pad)
    out = ("..." if start > line_start else "") + text[start:end].strip() + ("..." if end < line_end else "")
    return clean(out, SNIPPET_LIMIT)


def vet(gh, full, now=None):
    now = now or datetime.datetime.now(datetime.timezone.utc)
    checks, flags = {}, []
    result = {"repo": full, "verdict": None, "checks": checks, "flags": flags}

    # 1. Repo metadata. Without it nothing else can be judged.
    r = gh.get(f"/repos/{full}")
    meta = r.json() if r.ok else None
    if not isinstance(meta, dict) or "full_name" not in meta:
        checks["metadata"] = r.why() if not r.ok else "unreadable response"
        result["verdict"] = "NOT-FOUND" if r.status == 404 else "UNVERIFIED"
        if r.status == 404:
            checks["metadata"] = "not found, or private"
        return result
    checks["metadata"] = "ok"

    canonical = meta["full_name"]
    owner = canonical.split("/")[0]
    branch = meta.get("default_branch") or "HEAD"
    stars = meta.get("stargazers_count", 0)
    forks = meta.get("forks_count", 0)
    issues = meta.get("open_issues_count", 0)
    desc = meta.get("description") or ""
    created, pushed = parse_time(meta.get("created_at")), parse_time(meta.get("pushed_at"))
    result.update({
        "repo": clean(canonical, 140), "stars": stars, "forks": forks, "open_issues": issues,
        "language": clean(meta.get("language"), 40) if meta.get("language") else None,
        "license": clean((meta.get("license") or {}).get("spdx_id"), 40) if (meta.get("license") or {}).get("spdx_id") else None,
        "archived": bool(meta.get("archived")), "fork": bool(meta.get("fork")),
        "created_at": meta.get("created_at"), "pushed_at": meta.get("pushed_at"),
        "description": clean(desc, DESCRIPTION_LIMIT),
    })
    if canonical.lower() != full.lower():
        flag(flags, "CAUTION", "MOVED",
             f"{quoted(full, 140)} now redirects to {quoted(canonical, 140)}; make sure that is the repo you meant")

    # 2. File listing (one request for the whole tree).
    paths = None
    r = gh.get(f"/repos/{canonical}/git/trees/{urllib.parse.quote(branch, safe='')}?recursive=1")
    tree = r.json() if r.ok else None
    if r.status == 409:  # "Git Repository is empty."
        checks["files"] = "ok"
        paths = []
    elif not isinstance(tree, dict) or not isinstance(tree.get("tree"), list):
        checks["files"] = r.why() if not r.ok else "unreadable response"
    else:
        blobs = [t for t in tree["tree"] if t.get("type") == "blob"]
        paths = [t.get("path", "") for t in blobs]
        checks["files"] = "ok"
        if tree.get("truncated"):
            checks["files"] = "partial: GitHub truncated the file listing (repo too large)"
    if paths == []:
        flag(flags, "CAUTION", "EMPTY", "repo has no files on its default branch")

    # 3. README: pipe-to-shell and agent-config instructions.
    r = gh.get(f"/repos/{canonical}/readme", raw=True)
    readme = ""
    if r.ok:
        readme = r.body[:README_LIMIT]
        checks["readme"] = "ok"
        if r.truncated or len(r.body) > README_LIMIT:
            checks["readme"] = f"partial: README is longer than {README_LIMIT // 1_000_000} MB; only the start was scanned"
    elif r.status == 404:
        checks["readme"] = "ok"
        if paths:
            flag(flags, "CAUTION", "NO-README", "no README, so nothing tells you what it installs")
    else:
        checks["readme"] = r.why()
    # Join shell line continuations, so "curl ... \" + "| bash" reads as one line.
    joined = re.sub(r"\\\r?\n[ \t]*", " ", readme)
    for text in (joined, desc):
        m = PIPE_TO_SHELL.search(text)
        if m:
            flag(flags, "CAUTION", "PIPE-TO-SHELL", "install runs a downloaded script without saving it "
                 f"first; read the script first: {json.dumps(snippet(text, m), ensure_ascii=False)}")
            break
    m = AGENT_CONFIG.search(readme)
    if m:
        flag(flags, "CAUTION", "AGENT-CONFIG",
             "README mentions agent settings or hooks; check what the install changes: "
             f"{json.dumps(snippet(readme, m), ensure_ascii=False)}")

    # 4. Files that run code on install or on session start.
    if paths:
        root = {p for p in paths if "/" not in p}
        for p in sorted(root):
            if p.lower() in ROOT_INSTALLERS:
                flag(flags, "CAUTION", "INSTALLER", f"ships {quoted(p, 60)}; read it before running it")
        hook_files = sorted(p for p in paths
                            if p.endswith("hooks/hooks.json") or re.search(r"(^|/)\.claude/settings(\.local)?\.json$", p))
        if hook_files:
            flag(flags, "CAUTION", "AGENT-HOOKS",
                 f"ships hook config files ({', '.join(quoted(h, 100) for h in hook_files[:3])}); "
                 "an agent that loads them can run shell commands without asking")
        if ".mcp.json" in root:
            flag(flags, "CAUTION", "MCP-CONFIG", "ships .mcp.json; it starts MCP servers when you open the folder and approve them")
        manifest_problems = []
        if "package.json" in root:
            r = gh.get(f"/repos/{canonical}/contents/package.json?ref={urllib.parse.quote(branch, safe='')}", raw=True)
            pkg = r.json() if r.ok else None
            if not r.ok:
                manifest_problems.append(f"package.json: {r.why()}")
            elif not isinstance(pkg, dict):
                manifest_problems.append("package.json is not valid JSON")
            else:
                scripts = pkg.get("scripts") if isinstance(pkg.get("scripts"), dict) else {}
                hits = [f"{k}: {quoted(scripts[k], 50)}" for k in NPM_LIFECYCLE if k in scripts][:3]
                if hits:
                    flag(flags, "CAUTION", "INSTALL-SCRIPT",
                         "package.json runs code on npm install: " + "; ".join(hits))
        if "setup.py" in root:
            r = gh.get(f"/repos/{canonical}/contents/setup.py?ref={urllib.parse.quote(branch, safe='')}", raw=True)
            if not r.ok:
                manifest_problems.append(f"setup.py: {r.why()}")
            else:
                found = sorted({m.group(0).rstrip("(") for m in SETUP_PY_RISK.finditer(r.body)})
                if found:
                    flag(flags, "CAUTION", "INSTALL-SCRIPT",
                         f"setup.py runs extra code at install (uses {', '.join(found[:4])})")
        checks["manifests"] = "; ".join(manifest_problems) if manifest_problems else "ok"
    elif paths is None:
        checks["manifests"] = "skipped: no file listing"
    else:
        checks["manifests"] = "ok"

    # 5. Owner account age.
    r = gh.get(f"/users/{owner}")
    user = r.json() if r.ok else None
    owner_created = parse_time(user.get("created_at")) if isinstance(user, dict) else None
    if owner_created is None:
        checks["owner"] = r.why() if not r.ok else "unreadable response"
    else:
        checks["owner"] = "ok"
        days = (now - owner_created).days
        result["owner_age_days"] = days
        if days < NEW_OWNER_DAYS:
            flag(flags, "CAUTION", "NEW-OWNER", f"owner account {quoted(owner, 60)} is {days} days old")

    # 6. Risk signals. Each one alone has ordinary explanations (a real launch
    # can be starred before anyone forks it; a new account can be real).
    # NEW-OWNER and STAR-PATTERN are not independent: a new account's repos are
    # always young, so a new lab's first paper repo shows both. The top verdict
    # therefore needs DOWNLOAD-WORDING, which neither of them implies, plus one
    # of the other two.
    age_months = months_between(created, now) if created else None
    phrases = sorted({m.group(0).lower() for m in DOWNLOAD_PHRASES.finditer(desc)})
    if len(phrases) >= DOWNLOAD_PHRASES_NEEDED:
        flag(flags, "CAUTION", "DOWNLOAD-WORDING",
             "description combines the phrases " + " and ".join(f'"{p}"' for p in phrases))
    if (stars > STAR_PATTERN_MIN_STARS and forks == 0 and issues == 0
            and age_months is not None and age_months < STAR_PATTERN_MAX_AGE_MONTHS):
        flag(flags, "CAUTION", "STAR-PATTERN",
             f"{stars} stars but 0 forks and 0 issues, created {months_text(age_months)} ago")
    codes = [f["code"] for f in flags]
    others = [c for c in ("STAR-PATTERN", "NEW-OWNER") if c in codes]
    if "DOWNLOAD-WORDING" in codes and others:
        flag(flags, TOP, "COMBINED-SIGNALS", f"DOWNLOAD-WORDING together with {' and '.join(others)}")

    # 7. Maintenance.
    if meta.get("archived"):
        flag(flags, "CAUTION", "ARCHIVED", "archived: read-only and unmaintained")
    if pushed is None:
        checks["metadata"] = "partial: no last-push date"
    elif months_between(pushed, now) > ABANDONED_MONTHS:
        flag(flags, "CAUTION", "STALE", f"no push in {months_text(months_between(pushed, now))}")
    if meta.get("fork"):
        parent = quoted((meta.get("parent") or {}).get("full_name", "another repo"), 140)
        flag(flags, "CAUTION", "FORK", f"fork of {parent}; check whether you want the original instead")

    incomplete = any(v != "ok" for v in checks.values())
    if any(f["level"] == TOP for f in flags):
        result["verdict"] = TOP
    elif incomplete:
        result["verdict"] = "UNVERIFIED"
    elif flags:
        result["verdict"] = "CAUTION"
    else:
        result["verdict"] = "OK"
    return result


# ---------------------------------------------------------------- output

def render(r):
    lines = [f"{r['repo']}  ->  {r['verdict']}"]
    if "stars" in r:
        pushed = (r.get("pushed_at") or "?")[:10]
        lines.append(f"  {r['stars']} stars, {r['forks']} forks, {r.get('language') or 'no language'}, "
                     f"license {r.get('license') or 'none'}, last push {pushed}, {r['open_issues']} open issues/PRs")
        if r.get("description"):
            lines.append(f"  {json.dumps(r['description'], ensure_ascii=False)}")
    for f in r["flags"]:
        lines.append(f"  [{f['level']}] {f['code']}: {f['message']}")
    missed = {k: v for k, v in r["checks"].items() if v != "ok"}
    for k, v in missed.items():
        lines.append(f"  [NOT CHECKED] {k}: {clean(v, MESSAGE_LIMIT)}")
    if r["verdict"] == "OK":
        lines.append("  every check ran; no red flags")
    return "\n".join(lines)


class Parser(argparse.ArgumentParser):
    def error(self, message):
        self.print_usage(sys.stderr)
        print(f"repo-vet: error: {message}", file=sys.stderr)
        sys.exit(USAGE_ERROR)


def main(argv=None, gh=None, now=None):
    p = Parser(prog="repo-vet", description="Check a GitHub repo before you clone or install it.",
               epilog="Exit codes: 0 OK, 1 CAUTION, 2 UNVERIFIED or not found, 3 HIGH-RISK-SIGNALS, 4 usage error.")
    p.add_argument("repos", nargs="+", metavar="owner/repo", help="repo slug or GitHub URL")
    p.add_argument("--json", action="store_true", help="print JSON instead of text")
    args = p.parse_args(argv)

    slugs = []
    for raw in args.repos:
        s = parse_slug(raw)
        if s is None:
            p.error(f"not a GitHub repo: {raw!r} (expected owner/repo or a github.com URL)")
        slugs.append(s)

    gh = gh or GitHub(find_token())
    results = [vet(gh, s, now=now) for s in slugs]
    if args.json:
        print(json.dumps(results, indent=2))
    else:
        print("\n\n".join(render(r) for r in results))
    return max(EXIT[r["verdict"]] for r in results)


if __name__ == "__main__":
    sys.exit(main())
