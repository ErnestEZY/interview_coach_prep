"""
Repo Invariants — frontend/ is served as-is, with no build step
Tests: referenced files exist, app.js and app.min.js agree, the shared
stylesheet carries one cache-busting version, and no page asks
styles.min.css for rules only styles.css defines
No database or network required: every check reads files in the tree.

These are not style rules. Each one is a way this repository can ship a
broken page while every other test stays green, so they belong in the suite
`Backend Tests` already runs rather than in a new CI job.

If one fails, the fix is in the frontend, not here.
"""
import hashlib
import os
import re

import pytest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
FRONTEND = os.path.join(ROOT, "frontend")
JS_DIR = os.path.join(FRONTEND, "static", "js")
CSS_DIR = os.path.join(FRONTEND, "static", "css")

# Both quote styles: the admin pages are hand-written and are not consistent.
REF = re.compile(r"""(?:src|href)\s*=\s*["']([^"']+)["']""")
# A ref with a file extension points at a file. Without one it is a route
# (`/api/auth/oauth/github`) or a value Vue fills in later (`fileUrl`), and
# there is nothing on disk to find.
FILE_SUFFIX = re.compile(
    r"\.(?:css|js|png|ico|jpe?g|svg|webp|gif|html|json|woff2?|ttf|pdf|mp4)$", re.I
)
CSS_VERSION = re.compile(r"styles\.min\.css\?v=([0-9A-Za-z._-]+)")
CLASS_USE = re.compile(r'class\s*=\s*"([^"]*)"')
CLASS_RULE = re.compile(r"\.([A-Za-z_][\w-]*)")
# A class name inside a <script> is JavaScript (`'bg-danger'` in a :class
# expression), not a request for a stylesheet rule. Strip those blocks before
# reading class attributes.
SCRIPT_OR_STYLE = re.compile(r"<(script|style)\b.*?</\1>", re.S | re.I)


def _pages():
    """Every HTML page under frontend/, i.e. everything the app can serve."""
    found = []
    for dirpath, _dirnames, filenames in os.walk(FRONTEND):
        found += [
            os.path.join(dirpath, name) for name in filenames if name.endswith(".html")
        ]
    return sorted(found)


def _read(path):
    with open(path, encoding="utf-8") as handle:
        return handle.read()


def _digest(path):
    with open(path, "rb") as handle:
        return hashlib.sha256(handle.read()).hexdigest()


def _static_refs(html):
    """Yield (as written, path without query) for each ref that names a file."""
    for ref in REF.findall(html):
        if ref.startswith(
            ("http://", "https://", "//", "mailto:", "tel:", "data:", "#", "javascript:")
        ):
            continue
        target = ref.split("?")[0].split("#")[0]
        if target and FILE_SUFFIX.search(target):
            yield ref, target


def _classes(html):
    """Class names used by markup only."""
    names = set()
    for attr in CLASS_USE.findall(SCRIPT_OR_STYLE.sub("", html)):
        names.update(attr.split())
    return names


class TestStaticAssetReferences:
    """
    Every file a page points at is actually in the tree.

    The pages address assets from the web root (`/static/...`), not from the
    directory the page lives in, and FastAPI mounts `frontend/` there. So a ref
    that looks correct beside the file can still 404 in the browser, and a
    rename can leave a dead link with nothing failing.
    """

    def test_every_referenced_asset_exists(self):
        missing = []
        for page in _pages():
            for ref, target in _static_refs(_read(page)):
                base = FRONTEND if target.startswith("/") else os.path.dirname(page)
                resolved = os.path.normpath(os.path.join(base, target.lstrip("/")))
                if not os.path.exists(resolved):
                    missing.append(f"{os.path.relpath(page, ROOT)} -> {ref}")

        assert not missing, "these references name files that do not exist:\n  " + "\n  ".join(
            missing
        )

    def test_the_scan_is_not_vacuous(self):
        # A regex that quietly stops matching would make the check above pass
        # forever. These floors are far below the real counts (21 pages, 202
        # refs), so they only fire if the scan has stopped seeing the pages.
        pages = _pages()
        refs = [ref for page in pages for ref, _ in _static_refs(_read(page))]

        assert len(pages) >= 15
        assert len(refs) >= 150


class TestMinifiedTwin:
    """
    `app.js` and `app.min.js` are the same file under two names.

    Every page loads `app.min.js`; nobody loads `app.js`. There is no minifier
    in the pipeline — `app.min.js` is checked in and edited by hand. An edit
    made only to `app.js` therefore reaches no browser and no test, and the
    page silently keeps running the previous code.

    If a real minification step is added, replace this with a test that runs it
    and compares the output; until then, identical bytes is the contract.
    """

    def test_application_script_twins_are_identical(self):
        source = os.path.join(JS_DIR, "app.js")
        shipped = os.path.join(JS_DIR, "app.min.js")

        assert _digest(source) == _digest(shipped), (
            "app.js and app.min.js have drifted. Every page loads app.min.js, "
            "so a change made only to app.js never reaches production. There is "
            "no build step: copy app.js over app.min.js."
        )


class TestSharedStylesheetCacheBust:
    """
    One `?v=` per deploy for the stylesheet five pages share.

    `index`, `about`, `dashboard`, `login` and `register` all link
    `styles.min.css?v=N`. Browsers and the service worker (frontend/sw.js) key
    the cached copy on that string, so bumping it on four pages and forgetting
    the fifth serves one page stale CSS after a deploy — which presents as a
    layout bug on a single page, not as a caching bug.
    """

    def test_all_pages_share_one_version(self):
        seen = {}
        for page in _pages():
            for version in CSS_VERSION.findall(_read(page)):
                seen.setdefault(version, []).append(os.path.relpath(page, ROOT))

        if not seen:
            pytest.skip("no page links styles.min.css any more")

        assert len(seen) == 1, "styles.min.css is linked with more than one version:\n  " + "\n  ".join(
            f"?v={version}: {', '.join(pages)}" for version, pages in sorted(seen.items())
        )


class TestMinifiedStylesheetCoverage:
    """
    A page only asks for rules its own stylesheet can serve.

    `styles.css` is the source and `styles.min.css` is a hand-maintained copy
    of it, so the two drift: adding a component to `styles.css` without adding
    it to `styles.min.css` leaves it styled on the pages that link the source
    and unstyled on the five that link the copy.

    Only classes the full stylesheet defines are considered, so Bootstrap
    utilities (`mb-3`, `d-none`) are never expected in the copy.
    """

    def test_pages_using_the_copy_use_no_source_only_class(self):
        source = set(CLASS_RULE.findall(_read(os.path.join(CSS_DIR, "styles.css"))))
        copy = set(CLASS_RULE.findall(_read(os.path.join(CSS_DIR, "styles.min.css"))))
        source_only = source - copy

        if not source_only:
            pytest.skip("styles.min.css is regenerated from styles.css")

        broken = {}
        for page in _pages():
            html = _read(page)
            if "styles.min.css" not in html:
                continue
            uses = _classes(html) & source_only
            if uses:
                broken[os.path.relpath(page, ROOT)] = sorted(uses)

        assert not broken, (
            "these pages load styles.min.css but use classes only styles.css "
            "defines:\n  "
            + "\n  ".join(f"{page}: {', '.join(names)}" for page, names in broken.items())
        )
