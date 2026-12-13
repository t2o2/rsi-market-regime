"""Build hook for the Pages site in `mkdocs.yml`.

Three site pages render a file that lives elsewhere in the repo: the landing
page is `README.md`, the goal page is `GOAL.md`, and the reports page is
`reports/README.md`. Reading those files here keeps each one at its single
place in the repo, with no copy to drift, and a missing source fails the build
instead of publishing an empty page.

Those files are written for the repository, where a spec link looks like
`docs/specs/<slug>.md`. On the site every page lives under `docs/`, so the
prefix is mapped away. Only link targets change; the text is used as written.
"""

import re
from pathlib import Path

# Site page (relative to docs_dir) -> the repo file it renders.
PAGES = {
    "index.md": "../README.md",
    "GOAL.md": "../GOAL.md",
    "reports.md": "../reports/README.md",
}

# `[text](docs/specs/<slug>.md)` -> `[text](specs/<slug>.md)`
_REPO_ROOT_DOC_LINK = re.compile(r"\]\(docs/(?P<path>[^)\s]+)\)")


def on_page_markdown(markdown, *, page, config, files):
    source = PAGES.get(page.file.src_uri)
    if source is None:
        return markdown

    path = Path(page.file.abs_src_path).parent / source
    text = path.read_text(encoding="utf-8")
    return _REPO_ROOT_DOC_LINK.sub(r"](\g<path>)", text)
