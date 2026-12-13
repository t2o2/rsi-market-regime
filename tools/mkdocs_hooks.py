"""Build hook for the Pages site in `mkdocs.yml`.

Three site pages render a file that lives elsewhere in the repo: the landing
page is `README.md`, the goal page is `GOAL.md`, and the reports page is
`reports/README.md`. Reading those files here keeps each one at its single
place in the repo, with no copy to drift, and a missing source fails the build
instead of publishing an empty page.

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


def on_page_markdown(markdown, *, page, config, files):
    source = PAGES.get(page.file.src_uri)
    if source is None:
        return markdown

    docs_dir = Path(page.file.abs_src_path).parent
    text = (docs_dir / source).read_text(encoding="utf-8")
    return render_repo_page(text, docs_dir=docs_dir, repo_root=docs_dir.parent)
