#!/usr/bin/env python3
"""Write the synthetic fixtures in tests/fixtures/.

    python3 tests/make_synthetic_fixtures.py

These describe no real repo. Owner names carry a double hyphen, which GitHub
won't register, so a fixture can never label a real account. The
HIGH-RISK-SIGNALS cases live here for that reason. So do the generic shapes
of legitimate repos that an earlier heuristic misjudged (a tiny HTML demo, a
licensing example); their values are invented, not copied from those repos.
"""
import json
import pathlib

OUT = pathlib.Path(__file__).resolve().parent / "fixtures"
RECORDED_AT = "2025-03-14T12:00:00+00:00"
NOTE = "Invented data shaped like a real API response; it describes no real repo."


def write(name, repo, meta, files, owner_created, extra=None, owner_type="User"):
    owner = repo.split("/")[0]
    base = {"full_name": repo, "default_branch": "main", "archived": False, "fork": False,
            "license": {"spdx_id": "MIT"}, "open_issues_count": 0}
    base.update(meta)
    responses = {
        f"/repos/{repo}": {"status": 200, "body": json.dumps(base)},
        f"/repos/{repo}/git/trees/main?recursive=1": {"status": 200, "body": json.dumps(
            {"truncated": False, "tree": [{"path": p, "type": "blob", "size": s} for p, s in files]})},
        f"/repos/{repo}/readme": {"status": 200, "body": "(synthetic README)\n"},
        f"/users/{owner}": {"status": 200, "body": json.dumps(
            {"login": owner, "type": owner_type, "created_at": owner_created})},
    }
    responses.update(extra or {})
    data = {"repo": repo, "recorded_at": RECORDED_AT, "synthetic": NOTE, "responses": responses}
    (OUT / f"{name}.json").write_text(json.dumps(data, indent=1) + "\n")


def main():
    # Stars with no forks or issues on a young repo, from a two-month-old account.
    # The two signals overlap (a new account's repos are always young): CAUTION.
    write("caution_star_pattern_new_owner", "fake--owner/star-pattern",
          dict(stargazers_count=240, forks_count=0, description="An example app",
               created_at="2025-02-03T09:00:00Z", pushed_at="2025-02-04T10:00:00Z",
               language="JavaScript", size=410),
          [("README.md", 2400), ("LICENSE", 1070), ("index.html", 450), ("package.json", 300),
           ("src/main.js", 1800), ("src/app.css", 900)],
          "2025-01-10T08:00:00Z",
          {"/repos/fake--owner/star-pattern/contents/package.json?ref=main": {"status": 200, "body": json.dumps(
              {"name": "example-app", "scripts": {"dev": "vite", "build": "vite build"}}, indent=1)}})

    # Two download phrases in the description, from a five-week-old account.
    write("high_risk_download_wording", "fake--owner2/download-page",
          dict(stargazers_count=40, forks_count=0, license=None,
               description="Example Pro 2026 Free Download Full Version",
               created_at="2025-02-15T09:00:00Z", pushed_at="2025-03-01T10:00:00Z",
               language="HTML", size=900),
          [("README.md", 3000), ("index.html", 40000)],
          "2025-02-07T08:00:00Z")

    # An established tool whose package.json runs code on npm install.
    write("caution_install_script", "fake--owner9/review-agent",
          dict(stargazers_count=2400, forks_count=230, open_issues_count=30,
               description="Extendable code review agent", created_at="2022-08-01T09:00:00Z",
               pushed_at="2025-03-01T10:00:00Z", language="TypeScript", size=6500),
          [("README.md", 5500), ("LICENSE", 1070), ("package.json", 2000), ("src/index.ts", 8000),
           ("src/review.ts", 12000), ("patches/example.patch", 900)],
          "2019-01-24T08:00:00Z",
          {"/repos/fake--owner9/review-agent/contents/package.json?ref=main": {"status": 200, "body": json.dumps(
              {"name": "review-agent", "scripts": {"build": "tsc", "postinstall": "patch-package"}}, indent=1)}})

    # A new research lab's first paper repo: a young org account, a few hundred
    # stars from the paper's readers, nobody has forked it or filed an issue yet.
    write("caution_new_lab_paper", "fake--lab/paper-code",
          dict(stargazers_count=320, forks_count=0, license={"spdx_id": "Apache-2.0"},
               description="Official code for our 2025 conference paper on retrieval-augmented agents",
               created_at="2025-02-12T09:00:00Z", pushed_at="2025-03-05T10:00:00Z",
               language="Python", size=2400),
          [("README.md", 7000), ("requirements.txt", 400), ("src/train.py", 9000), ("src/eval.py", 5000),
           ("configs/base.yaml", 800)],
          "2025-02-01T08:00:00Z", owner_type="Organization")

    # A tiny, popular HTML demo: three files, no docs folder.
    write("ok_html_demo", "fake--owner3/html-demo",
          dict(stargazers_count=8200, forks_count=5100, open_issues_count=12,
               description="A small example page for practicing pull requests",
               created_at="2016-05-10T09:00:00Z", pushed_at="2025-01-15T10:00:00Z",
               language="HTML", size=4),
          [("README.md", 300), ("index.html", 1100), ("styles.css", 600)],
          "2013-04-02T08:00:00Z")

    # Licensing-vendor shapes: "keygen", "license key", and "product key" are
    # ordinary words here and must not count as download wording.
    write("ok_licensing_example", "fake--owner6/licensing-example",
          dict(stargazers_count=60, forks_count=15, open_issues_count=2,
               description="Example desktop app that validates a license key with a Keygen-style "
                           "licensing API and serves auto-updates",
               created_at="2019-03-01T09:00:00Z", pushed_at="2024-11-20T10:00:00Z",
               language="HTML", size=120),
          [("README.md", 2000), ("index.html", 3000), ("main.js", 4000), ("package.json", 500)],
          "2017-02-01T08:00:00Z",
          {"/repos/fake--owner6/licensing-example/contents/package.json?ref=main": {"status": 200, "body": json.dumps(
              {"name": "licensing-example", "scripts": {"start": "electron ."}}, indent=1)}})
    write("ok_licensing_api", "fake--owner7/licensing-api",
          dict(stargazers_count=1100, forks_count=70, open_issues_count=20,
               description="Software licensing and distribution API: keygen, license keys, product keys, "
                           "activation, and a free download portal for releases",
               created_at="2018-01-15T09:00:00Z", pushed_at="2025-03-10T10:00:00Z",
               language="Ruby", size=9000),
          [("README.md", 5000), ("Gemfile", 3000), ("app/models/license.rb", 6000)],
          "2016-06-01T08:00:00Z")
    # A setup guide "with a trial license key", from an account a few weeks old:
    # one signal (NEW-OWNER), so CAUTION at most.
    write("caution_trial_key_setup", "fake--owner8/basic-setup",
          dict(stargazers_count=3, forks_count=1, description="Basic setup to run the app locally with a trial license key",
               created_at="2025-02-20T09:00:00Z", pushed_at="2025-03-01T10:00:00Z",
               language="HTML", size=40),
          [("README.md", 1800), ("index.html", 2500), ("docker-compose.yml", 900)],
          "2025-02-01T08:00:00Z")

    # A skills collection that GitHub reports as HTML because Markdown isn't counted.
    write("ok_html_skill_pack", "fake--owner4/skill-pack",
          dict(stargazers_count=80, forks_count=10, open_issues_count=1,
               description="Prompt and skill collection for coding agents",
               created_at="2024-09-01T09:00:00Z", pushed_at="2025-03-10T10:00:00Z",
               language="HTML", size=150),
          [("README.md", 6000), ("index.html", 26000), ("skills/review/SKILL.md", 4000),
           ("skills/plan/SKILL.md", 3500), ("docs/architecture.md", 24000)],
          "2016-09-14T08:00:00Z")

    # An awesome-list: one big README, no language, lots of stars and forks.
    write("ok_awesome_list", "fake--owner5/awesome-example",
          dict(stargazers_count=50000, forks_count=6000, open_issues_count=30,
               description="A curated list of example resources",
               created_at="2015-07-01T09:00:00Z", pushed_at="2025-03-12T10:00:00Z",
               language=None, size=2000, license={"spdx_id": "CC0-1.0"}),
          [("readme.md", 90000), ("contributing.md", 2500), ("code-of-conduct.md", 3000),
           (".github/workflows/main.yml", 400)],
          "2012-03-01T08:00:00Z")


if __name__ == "__main__":
    main()
