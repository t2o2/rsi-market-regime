"""Guards for the GitHub Pages site.

The site publishes an explicit list of pages: a page appears only when someone
adds it to the nav, so a new report cannot reach the public site by being
written into `reports/`. The sealed verification window (2021-01-04 to
2026-12-11) is published once its verification marker is on `main`;
verification results never appear. The live dashboard page is generated from
the long-lived `site-data` branch only while that marker is valid, so its nav
entry does not commit a rendered page to `main`.

The tests read `mkdocs.yml` as data, so a nav that turns into a glob, a page
that leaves the nav, or a workflow that stops deploying is caught here.
"""

import re
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
MKDOCS = ROOT / "mkdocs.yml"
WORKFLOW = ROOT / ".github" / "workflows" / "pages.yml"
README = ROOT / "README.md"
SITE_URL = "https://t2o2.github.io/rsi-market-regime/"

EXPECTED_NAV = [
    "index.md",
    "GOAL.md",
    "specs/v1-scope-and-regime-taxonomy.md",
    "specs/regime-signal-output.md",
    "specs/sleeve-signal-output.md",
    "specs/self-improvement-metrics-and-evaluation-loop.md",
    "specs/raw-feed-catalogue.md",
    "ingestion.md",
    "classification.md",
    "dashboard.md",
    "dashboard.html",
    "reports.md",
]


@pytest.fixture(scope="module")
def config():
    assert MKDOCS.is_file(), "mkdocs.yml is missing from the repo root"
    return yaml.safe_load(MKDOCS.read_text(encoding="utf-8"))


def nav_paths(nav):
    """Flatten a mkdocs nav into the doc paths it names, in order."""
    paths = []
    for item in nav:
        if isinstance(item, str):
            paths.append(item)
        elif isinstance(item, dict):
            for value in item.values():
                if isinstance(value, str):
                    paths.append(value)
                else:
                    paths.extend(nav_paths(value))
        else:
            raise AssertionError(f"unexpected nav entry {item!r}")
    return paths


def test_nav_is_an_explicit_list_of_pages(config):
    nav = config["nav"]
    assert isinstance(nav, list) and nav, "nav must be a non-empty list"

    paths = nav_paths(nav)
    assert len(paths) == len(set(paths)), f"duplicate nav entries in {paths}"

    for path in paths:
        assert not any(mark in path for mark in "*?[]"), (
            f"nav entry {path!r} is a pattern, not one page; the nav is an explicit list"
        )
        assert path.endswith(".md") or path == "dashboard.html", (
            f"nav entry {path!r} is not a markdown page or the published dashboard"
        )


def test_nav_publishes_the_agreed_first_version(config):
    assert nav_paths(config["nav"]) == EXPECTED_NAV


def test_every_nav_page_exists_and_every_page_is_listed(config):
    docs_dir = (ROOT / config.get("docs_dir", "docs")).resolve()
    assert docs_dir.is_dir(), f"docs_dir {docs_dir} does not exist"

    listed = set(nav_paths(config["nav"]))
    listed_pages = {path for path in listed if path.endswith(".md")}
    on_disk = {path.relative_to(docs_dir).as_posix() for path in docs_dir.rglob("*.md")}

    assert sorted(on_disk) == sorted(listed_pages), (
        "every markdown page under docs/ must be in the nav and every nav page must exist; "
        f"on disk but not listed: {sorted(on_disk - listed_pages)}; "
        f"listed but missing: {sorted(listed_pages - on_disk)}"
    )
    # The live dashboard is generated from site-data by the hook, never
    # committed as a rendered page to main.
    assert "dashboard.html" in listed
    assert not (docs_dir / "dashboard.html").exists()


def hook_module():
    hook = ROOT / "tools" / "mkdocs_hooks.py"
    assert hook.is_file(), "mkdocs_hooks.py is missing; the site would publish empty pages"
    namespace = {"__file__": str(hook)}
    exec(compile(hook.read_text(encoding="utf-8"), str(hook), "exec"), namespace)
    return namespace


def render_repo_page(markdown):
    return hook_module()["render_repo_page"](
        markdown, docs_dir=ROOT / "docs", repo_root=ROOT
    )


def test_landing_page_and_reports_page_include_their_single_source():
    namespace = hook_module()
    pages = namespace["PAGES"]

    assert pages == {
        "index.md": "../README.md",
        "GOAL.md": "../GOAL.md",
        "reports.md": "../reports/README.md",
    }, "the site and the repo files it renders have drifted apart"

    docs_dir = ROOT / "docs"
    for site_page, repo_page in pages.items():
        assert (docs_dir / site_page).is_file(), f"docs/{site_page} is missing from the nav tree"
        source = (docs_dir / site_page).parent / repo_page
        assert source.is_file(), f"docs/{site_page} renders {source}, which does not exist"


def test_the_pages_are_not_copies_of_their_source():
    # A copy drifts; each site page must be a stub over the repo file.
    docs_dir = ROOT / "docs"
    for site_page, repo_page in {
        "index.md": "README.md",
        "GOAL.md": "GOAL.md",
        "reports.md": "reports/README.md",
    }.items():
        source = (ROOT / repo_page).read_text(encoding="utf-8")
        rendered = (docs_dir / site_page).read_text(encoding="utf-8")
        assert len(rendered) < 500, f"docs/{site_page} is large enough to be a copy of {repo_page}"
        assert source.splitlines()[0] not in rendered, (
            f"docs/{site_page} looks like a copy of {repo_page}, not a stub over it"
        )


def test_the_hook_is_loaded_by_the_site_config():
    config = yaml.safe_load(MKDOCS.read_text(encoding="utf-8"))
    assert config["hooks"] == ["tools/mkdocs_hooks.py"]


def test_repo_files_that_are_not_pages_link_to_github():
    # README.md links pyproject.toml, AGENTS.md and LICENSE. None is a site
    # page, so a published landing page must send the reader to GitHub rather
    # than to a path the site does not have.
    out = render_repo_page(
        "[pyproject](pyproject.toml)\n"
        "[agents](AGENTS.md)\n"
        "[licence](LICENSE)\n"
        "[goal](GOAL.md)\n"
        "[spec](docs/specs/raw-feed-catalogue.md)\n"
        "[uv](https://docs.astral.sh/uv/)\n"
    )

    base = "https://github.com/t2o2/rsi-market-regime/blob/main"
    assert f"]({base}/pyproject.toml)" in out
    assert f"]({base}/AGENTS.md)" in out
    assert f"]({base}/LICENSE)" in out
    assert "](GOAL.md)" in out, "a page in the nav must keep its site path"
    assert "](specs/raw-feed-catalogue.md)" in out, "a docs link must drop the docs/ prefix"
    assert "](https://docs.astral.sh/uv/)" in out, "an absolute link must pass through"


def test_a_link_to_no_known_file_is_left_alone():
    # Only a target that exists is redirected; a typo must still fail --strict.
    out = render_repo_page("[gone](no-such-file.md)\n")
    assert "](no-such-file.md)" in out


def test_readme_links_the_published_site():
    assert SITE_URL in README.read_text(encoding="utf-8"), (
        f"README.md does not link the published site at {SITE_URL}"
    )


@pytest.fixture(scope="module")
def workflow():
    assert WORKFLOW.is_file(), f"{WORKFLOW.relative_to(ROOT)} is missing"
    return yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))


def triggers(workflow):
    # PyYAML reads the bare `on:` key as the boolean True.
    return workflow.get("on", workflow.get(True))


def test_pages_workflow_runs_on_main_site_data_and_by_hand(workflow):
    config = triggers(workflow)
    assert config["push"]["branches"] == ["main", "site-data"], (
        "the site must redeploy when main changes or the daily dashboard is published"
    )
    assert "workflow_dispatch" in config, "the site must be publishable by hand"


def test_mkdocs_rule_comment_allows_publication_after_the_marker():
    text = " ".join(
        line.lstrip("#").strip() for line in MKDOCS.read_text(encoding="utf-8").splitlines()
    )
    assert (
        "published once its verification marker is on `main`; verification results never appear"
        in text
    )
    assert "must never appear on the site" not in text


def test_pages_workflow_has_the_permissions_and_concurrency_pages_needs(workflow):
    assert workflow["permissions"]["pages"] == "write"
    assert workflow["permissions"]["id-token"] == "write"
    assert workflow["concurrency"]["group"] == "pages"


def test_pages_workflow_builds_strict_and_deploys_the_artifact():
    text = WORKFLOW.read_text(encoding="utf-8")
    assert "uv run --frozen mkdocs build --strict" in text
    assert "actions/upload-pages-artifact" in text
    assert "actions/deploy-pages" in text


def test_pages_workflow_builds_main_docs_plus_the_site_data_dashboard():
    text = WORKFLOW.read_text(encoding="utf-8")
    assert "ref: main" in text, "the docs always come from main, even on a site-data push"
    assert "site-data" in text
    # The build hook, not a copied file, generates the dashboard page after the marker gate.
    assert "require_marker" in (ROOT / "tools" / "mkdocs_hooks.py").read_text(encoding="utf-8")


def test_every_action_is_pinned_to_a_commit_sha():
    # A floating major tag can stop existing without the workflow changing:
    # astral-sh/setup-uv published `v1`..`v7` and no `v8`+ major, so `@v10`
    # never resolved and the run died before the build started. A 40-character
    # commit SHA cannot go missing, and the comment beside it names the release.
    text = WORKFLOW.read_text(encoding="utf-8")
    refs = re.findall(r"uses:\s*([^\s@]+)@([^\s#]+)(\s*#\s*(\S+))?", text)

    assert refs, "the workflow has no `uses:` lines"
    for action, ref, _, comment in refs:
        assert re.fullmatch(r"[0-9a-f]{40}", ref), (
            f"{action} is pinned to {ref!r}, not a commit SHA; a tag that stops "
            "existing breaks the run before the build starts"
        )
        assert comment, f"{action} is pinned to a SHA without a version comment"
