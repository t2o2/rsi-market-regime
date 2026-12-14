"""Build hook for the Pages site in `mkdocs.yml`.

Three site pages render a file that lives elsewhere in the repo: the landing
page is `README.md`, the goal page is `GOAL.md`, and the reports page is
`reports/README.md`. Reading those files here keeps each one at its single
place in the repo, with no copy to drift, and a missing source fails the build
instead of publishing an empty page.

The live dashboard page (`dashboard.html`) is generated here from the long-lived
`site-data` branch, after the site gate (`market_regime.site`) confirms the
verification marker is on `main`. Without a valid marker the build fails and
names the marker file; without a published dashboard the page carries a notice
instead of data. The generated page is checked for restricted verification
fields and marker values before it enters the site.

Those files are written for the repository, where a spec link looks like
`docs/specs/<slug>.md`, so two link rules keep the published page working:

- a link into `docs/` drops the prefix, because on the site every page lives
  under `docs/`; and
- a link to a repo file that is not a site page (the `pyproject.toml` and
  `AGENTS.md` links in the README, the `LICENSE` link) becomes an absolute
  GitHub URL, because the site never publishes that file. Only a target that
  exists in the repo is rewritten: a typo stays broken and fails `--strict`.

Only link targets change. Nothing else in a page is touched.
"""

import re
from pathlib import Path

REPO = "t2o2/rsi-market-regime"
DASHBOARD_PAGE = "dashboard.html"
_NOT_PUBLISHED = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Live dashboard — not published yet</title>
</head>
<body>
<h1>Live dashboard</h1>
<p>The daily dashboard has not been published yet. It appears here after the
daily run on the maintainer's machine publishes it.</p>
</body>
</html>
"""

# Site page (relative to docs_dir) -> the repo file it renders.
PAGES = {
    "index.md": "../README.md",
    "GOAL.md": "../GOAL.md",
    "reports.md": "../reports/README.md",
}

# `[text](docs/specs/<slug>.md)` -> `[text](specs/<slug>.md)`
_REPO_ROOT_DOC_LINK = re.compile(r"\]\(docs/(?P<path>[^)\s]+)\)")

# `[text](target)` for any relative link.
_LINK_TARGET = re.compile(r"\]\((?P<target>[^)\s]+)\)")

# Links to these keep their relative path: an image or a document that the
# theme should serve itself, never a GitHub URL.
_ASSET_SUFFIXES = {".png", ".jpg", ".jpeg", ".gif", ".svg", ".webp", ".ico", ".pdf"}


def _link_repo_files_to_github(markdown, *, docs_dir, repo_root):
    def replace(match):
        target = match.group("target")
        path, _, anchor = target.partition("#")

        if not path or "://" in path or path.startswith(("/", "#", "..")):
            return match.group(0)
        if (docs_dir / path).exists():
            return match.group(0)
        if Path(path).suffix.lower() in _ASSET_SUFFIXES:
            return match.group(0)
        if (repo_root / path).is_file():
            suffix = f"#{anchor}" if anchor else ""
            return f"](https://github.com/{REPO}/blob/main/{path}{suffix})"
        return match.group(0)

    return _LINK_TARGET.sub(replace, markdown)


def render_repo_page(text, *, docs_dir, repo_root):
    """Return one repo-root page as site markdown."""
    text = _REPO_ROOT_DOC_LINK.sub(r"](\g<path>)", text)
    return _link_repo_files_to_github(text, docs_dir=docs_dir, repo_root=repo_root)


def dashboard_page(repo_root):
    """The live dashboard HTML, gated on the verification marker."""
    from market_regime import site

    repo_root = Path(repo_root)
    marker = site.require_marker(repo_root)
    source = repo_root / site.SITE_DATA_DIR / site.DASHBOARD_FILE
    if not source.is_file():
        return _NOT_PUBLISHED
    text = source.read_text(encoding="utf-8")
    site.check_site_payload(
        text,
        marker=marker,
        where=f"{site.SITE_DATA_DIR.as_posix()}/{site.DASHBOARD_FILE}",
    )
    return text


def on_files(files, config, **kwargs):
    """Add the generated live dashboard page once the marker gate passes."""
    from mkdocs.structure.files import File

    repo_root = Path(__file__).resolve().parents[1]
    content = dashboard_page(repo_root)
    files.append(File.generated(config, DASHBOARD_PAGE, content=content))
    return files


def on_page_markdown(markdown, *, page, config, files):
    source = PAGES.get(page.file.src_uri)
    if source is None:
        return markdown

    docs_dir = Path(page.file.abs_src_path).parent
    text = (docs_dir / source).read_text(encoding="utf-8")
    return render_repo_page(text, docs_dir=docs_dir, repo_root=docs_dir.parent)
