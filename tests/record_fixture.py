#!/usr/bin/env python3
"""Record the live GitHub API responses for one repo into tests/fixtures/.

    python3 tests/record_fixture.py owner/repo name [--keep-readme] [--as other/name [--desc TEXT]]

Writes tests/fixtures/<name>.json: {"recorded_at": ..., "responses": {path: {status, body}}}.
Tests replay it offline at the recorded time, so verdicts stay stable.

Every recording keeps only what repo-vet reads: the repo metadata fields in
META_FIELDS (plus a fork's parent name); owner login, type, and created_at;
file paths, types, and sizes; package.json name and scripts.
README text is replaced with a placeholder unless you pass --keep-readme
(use that only for a repo whose license lets you republish it).

--as stores the fixture under a placeholder name and scrubs everything that
could find the real repo again: timestamps shift by a random number of days,
counts and sizes are jittered, file names are replaced (except the names
repo-vet looks for), and package.json values are replaced. The scrubbed
fixture must produce the same verdict and flags, or nothing is written.
Use --as for any repo that comes out HIGH-RISK-SIGNALS: a heuristic is not proof, and the
fixture must never label a real account. Pick an owner name with a double
hyphen (fake--owner): GitHub won't register one, so it can never be real.
"""
import datetime
import importlib.util
import json
import pathlib
import random
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("repo_vet", ROOT / "scripts" / "repo-vet.py")
rv = importlib.util.module_from_spec(spec)
spec.loader.exec_module(rv)

README_PLACEHOLDER = "(README omitted from fixture)\n"
META_FIELDS = ("full_name", "default_branch", "stargazers_count", "forks_count", "open_issues_count",
               "description", "created_at", "pushed_at", "language", "license", "archived", "fork", "size")
# File and folder names repo-vet looks for. Everything else gets a generic name.
KEEP_NAMES = ({"package.json", "setup.py", "readme.md", "license", ".mcp.json", "hooks.json", "hooks",
               ".claude", "settings.json", "settings.local.json"}
              | rv.ROOT_INSTALLERS)
KEEP_EXT = {".js", ".ts", ".py", ".md", ".html", ".json", ".yml", ".yaml", ".sh", ".txt", ".css", ".jpg", ".png"}


def trim(path, status, body, keep_readme):
    """Cut a live response down to the fields repo-vet reads."""
    if status != 200 or body is None:
        return body
    if path.startswith("/repos/") and path.count("/") == 3:
        meta = json.loads(body)
        out = {k: meta.get(k) for k in META_FIELDS}
        if isinstance(out.get("license"), dict):
            out["license"] = {"spdx_id": out["license"].get("spdx_id")}
        if meta.get("parent"):
            out["parent"] = {"full_name": meta["parent"].get("full_name")}
        return json.dumps(out)
    if path.startswith("/users/"):
        user = json.loads(body)
        return json.dumps({k: user.get(k) for k in ("login", "type", "created_at")})
    if "/git/trees/" in path:
        tree = json.loads(body)
        return json.dumps({"truncated": tree.get("truncated", False), "tree": [
            {k: t[k] for k in ("path", "type", "size") if k in t} for t in tree["tree"]]})
    if path.endswith("/readme") and not keep_readme:
        return README_PLACEHOLDER
    if "/contents/package.json" in path:
        try:
            pkg = json.loads(body)
        except ValueError:
            return body
        if isinstance(pkg, dict):
            return json.dumps({"name": pkg.get("name"), "scripts": pkg.get("scripts", {})}, indent=1)
    return body


class Recorder:
    def __init__(self, gh, keep_readme=False):
        self.gh, self.responses, self.keep_readme = gh, {}, keep_readme

    def get(self, path, raw=False):
        r = self.gh.get(path, raw=raw)
        if r.error or r.rate_limited:
            sys.exit(f"refusing to record a failed request: {path}: {r.why()}")
        self.responses[path] = {"status": r.status, "body": trim(path, r.status, r.body, self.keep_readme)}
        return r


class Replay:
    def __init__(self, responses):
        self.responses = responses

    def get(self, path, raw=False):
        r = self.responses[path]
        return rv.Response(r["status"], r["body"] if r["status"] == 200 else None)


# ---------------------------------------------------------------- scrubbing

def jitter(n, rng, step=10):
    """Move a count off its real value. Zero stays zero; the result is rounded."""
    if not n:
        return n
    return max(step, int(round(n * rng.uniform(1.1, 1.5) / step)) * step)


def shift(iso, delta):
    t = rv.parse_time(iso)
    return None if t is None else (t - delta).strftime("%Y-%m-%dT%H:%M:%SZ")


def rename_paths(paths, rng):
    names = {}

    def new(segment):
        if segment.lower() in KEEP_NAMES:
            return segment
        if segment not in names:
            ext = pathlib.PurePosixPath(segment).suffix.lower()
            names[segment] = f"file{len(names) + 1}{ext if ext in KEEP_EXT else ''}"
        return names[segment]

    return {p: "/".join(new(s) for s in p.split("/")) for p in paths}


def anonymize(responses, slug, alias, desc, now, rng):
    """Return (responses, now) with nothing left that points to the real repo."""
    owner, alias_owner = slug.split("/")[0], alias.split("/")[0]
    # One shift for every timestamp, so every age (and the verdict) is preserved.
    delta = datetime.timedelta(days=rng.randint(400, 900), seconds=rng.randint(0, 86399))
    out = {}
    for path, r in responses.items():
        new_path = path.replace(f"/repos/{slug}", f"/repos/{alias}").replace(f"/users/{owner}", f"/users/{alias_owner}")
        body, status = r["body"], r["status"]
        if status == 200 and path == f"/repos/{slug}":
            meta = {k: json.loads(body).get(k) for k in META_FIELDS}
            meta.update(full_name=alias, description=desc,
                        created_at=shift(meta["created_at"], delta), pushed_at=shift(meta["pushed_at"], delta),
                        stargazers_count=jitter(meta["stargazers_count"], rng),
                        forks_count=jitter(meta["forks_count"], rng, 1),
                        open_issues_count=jitter(meta["open_issues_count"], rng, 1),
                        size=jitter(meta["size"], rng))
            if isinstance(meta.get("license"), dict):
                meta["license"] = {"spdx_id": meta["license"].get("spdx_id")}
            body = json.dumps(meta)
        elif status == 200 and path.startswith("/users/"):
            user = json.loads(body)
            body = json.dumps({"login": alias_owner, "type": user.get("type"),
                               "created_at": shift(user.get("created_at"), delta)})
        elif status == 200 and "/git/trees/" in path:
            tree = json.loads(body)
            names = rename_paths([t["path"] for t in tree["tree"]], rng)
            for t in tree["tree"]:
                t["path"] = names[t["path"]]
                if "size" in t:
                    t["size"] = jitter(t["size"], rng)
            body = json.dumps(tree)
        elif status == 200 and path.endswith("/readme"):
            body = README_PLACEHOLDER
        elif status == 200 and "/contents/package.json" in path:
            pkg = json.loads(body)
            scripts = pkg.get("scripts") if isinstance(pkg.get("scripts"), dict) else {}
            body = json.dumps({"name": "example", "scripts": {
                k: "example-command" for k in scripts if k in rv.NPM_LIFECYCLE}}, indent=1)
        elif status == 200 and "/contents/setup.py" in path:
            found = sorted({m.group(0) for m in rv.SETUP_PY_RISK.finditer(body)})
            body = "# placeholder: only the risky calls the real file made\n" + "\n".join(found) + "\n"
        out[new_path] = {"status": status, "body": body}
    return out, now - delta


def signature(result):
    return result["verdict"], sorted(f["code"] for f in result["flags"])


def main():
    argv = sys.argv[1:]
    opts = {"--as": None, "--desc": "(description omitted from fixture)"}
    for opt in opts:
        if opt in argv:
            i = argv.index(opt)
            opts[opt] = argv[i + 1]
            del argv[i:i + 2]
    args = [a for a in argv if a != "--keep-readme"]
    if len(args) != 2:
        sys.exit(__doc__)
    slug, name, alias = rv.parse_slug(args[0]), args[1], opts["--as"]
    now = datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0)
    rec = Recorder(rv.GitHub(rv.find_token()), keep_readme="--keep-readme" in sys.argv)
    result = rv.vet(rec, slug, now=now)
    responses = rec.responses
    if alias:
        want, rng = signature(result), random.Random()
        for _ in range(20):
            scrubbed, shifted_now = anonymize(responses, slug, alias, opts["--desc"], now, rng)
            result = rv.vet(Replay(scrubbed), alias, now=shifted_now)
            if signature(result) == want:
                break
        else:
            sys.exit(f"scrubbing kept changing the verdict ({want} vs {signature(result)}); nothing written")
        responses, slug, now = scrubbed, alias, shifted_now
    out = ROOT / "tests" / "fixtures" / f"{name}.json"
    out.write_text(json.dumps({"repo": slug, "recorded_at": now.isoformat(),
                               "responses": responses}, indent=1) + "\n")
    print(f"{out.relative_to(ROOT)}: {result['verdict']}, {out.stat().st_size // 1024} KB")


if __name__ == "__main__":
    main()
