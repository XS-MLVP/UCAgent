"""Validate documentation sources, rendered bilingual site, and PDF outputs."""

from html.parser import HTMLParser
import importlib.util
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest
from urllib.parse import unquote, urljoin, urlsplit

import yaml


ROOT = Path(__file__).resolve().parents[1]
DOCS_DIR = ROOT / "docs"
CONTENT_DIR = DOCS_DIR / "content"
FENCE_RE = re.compile(r"```.*?```|~~~.*?~~~", re.DOTALL)
ATTR_ID_RE = re.compile(r"\{\s*#([^}\s]+)\s*\}")
HTML_ID_RE = re.compile(r'<a\s+[^>]*id="([^"]+)"')


class _MkDocsYamlLoader(yaml.SafeLoader):
    """Load mkdocs.yml without importing pymdownx or MkDocs plugins."""


_MkDocsYamlLoader.add_multi_constructor(
    "tag:yaml.org,2002:python/", lambda loader, suffix, node: None
)


def load_mkdocs_config():
    """Return the parsed mkdocs.yml mapping."""
    return yaml.load((ROOT / "mkdocs.yml").read_text(encoding="utf-8"), Loader=_MkDocsYamlLoader)


def nav_pages(entries):
    """Yield the Markdown paths under a MkDocs section in reading order."""
    for entry in entries:
        target, = entry.values()
        if isinstance(target, list):
            yield from nav_pages(target)
        else:
            yield target


def nav_labels(entries):
    """Yield every navigation label defined in mkdocs.yml."""
    for entry in entries:
        label, target = next(iter(entry.items()))
        yield label
        if isinstance(target, list):
            yield from nav_labels(target)


def strip_fences(text):
    """Remove fenced code blocks before inspecting Markdown headings and links."""
    return FENCE_RE.sub("", text)


def slugify_heading(text):
    """Approximate pymdownx.slugs.slugify(case='lower') for static anchor checks."""
    cleaned = ATTR_ID_RE.sub("", text).strip()
    cleaned = re.sub(r"`([^`]+)`", r"\1", cleaned)
    cleaned = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", cleaned)
    cleaned = re.sub(r"[^\w\u4e00-\u9fff\s-]", "", cleaned.lower())
    return re.sub(r"[\s_]+", "-", cleaned).strip("-")


def collect_markdown_anchors(path):
    """Collect heading slugs and explicit anchor IDs from a Markdown document."""
    body = strip_fences(path.read_text(encoding="utf-8"))
    ids = set(HTML_ID_RE.findall(body))
    for match in re.finditer(r"^#{1,6}\s+(.+)$", body, re.MULTILINE):
        heading = match.group(1)
        explicit = ATTR_ID_RE.search(heading)
        ids.add(explicit.group(1) if explicit else slugify_heading(heading))
    for match in ATTR_ID_RE.finditer(body):
        ids.add(match.group(1))
    return ids


def plugin_config(config, name):
    """Return the mapping for a named plugin entry in mkdocs.yml."""
    for entry in config.get("plugins", []):
        if isinstance(entry, dict) and name in entry:
            return entry[name]
    return {}


class Page(HTMLParser):
    """Collect rendered language, links, images, headings, and searchable content."""

    def __init__(self, path):
        """Parse a built page without additional HTML dependencies."""
        super().__init__()
        self.language = None
        self.links = []
        self.alternates = {}
        self.language_controls = {}
        self.tabs = []
        self.logo = None
        self.sidebar_depth = 0
        self.sidebar_links = []
        self.refresh = None
        self.noscript_refresh = None
        self.noscript_depth = 0
        self.redirect_script = ""
        self.in_redirect_script = False
        self.directory_script = ""
        self.in_directory_script = False
        self.ids = set()
        self.article_links = []
        self.article_images = []
        self.article_h1 = ""
        self.article_text_len = 0
        self.article_depth = 0
        self.in_article_h1 = False
        self.feed(path.read_text(encoding="utf-8"))

    def handle_starttag(self, tag, attrs):
        """Capture navigation targets, images, and identifiers used by Markdown links."""
        attrs = dict(attrs)
        if tag == "html":
            self.language = attrs.get("lang")
        if tag == "noscript":
            self.noscript_depth += 1
        if tag == "script" and attrs.get("id") == "uc-language-redirect":
            self.in_redirect_script = True
        if tag == "script" and attrs.get("id") == "uc-directory-url":
            self.in_directory_script = True
        if tag == "meta" and attrs.get("http-equiv", "").lower() == "refresh":
            if self.noscript_depth:
                self.noscript_refresh = attrs.get("content")
            else:
                self.refresh = attrs.get("content")
        if attrs.get("id"):
            self.ids.add(attrs["id"])
        if tag == "article":
            self.article_depth += 1
        if self.article_depth and tag == "h1" and not self.article_h1:
            self.in_article_h1 = True
        if tag == "nav" and (self.sidebar_depth or "md-nav--primary" in attrs.get("class", "").split()):
            self.sidebar_depth += 1
        if tag == "a" and attrs.get("href"):
            self.links.append(attrs["href"])
            if attrs.get("data-md-component") == "logo":
                self.logo = attrs["href"]
            if "md-tabs__link" in attrs.get("class", "").split():
                self.tabs.append((attrs["href"], attrs.get("aria-current")))
            if self.sidebar_depth and "md-nav__link" in attrs.get("class", "").split():
                self.sidebar_links.append(attrs["href"])
            if self.article_depth:
                self.article_links.append(attrs["href"])
            if "uc-language-switch__link" in attrs.get("class", "").split():
                self.alternates[attrs.get("hreflang")] = attrs["href"]
                self.language_controls[attrs.get("hreflang")] = attrs
        if tag == "img" and attrs.get("src"):
            self.links.append(attrs["src"])
            if self.article_depth:
                self.article_images.append(attrs["src"])

    def handle_endtag(self, tag):
        """Track article scope independently of surrounding site navigation."""
        if tag == "h1":
            self.in_article_h1 = False
        if tag == "article":
            self.article_depth -= 1
        if tag == "nav" and self.sidebar_depth:
            self.sidebar_depth -= 1
        if tag == "noscript":
            self.noscript_depth -= 1
        if tag == "script":
            self.in_redirect_script = False
            self.in_directory_script = False

    def handle_data(self, data):
        """Retain rendered routing scripts and article text for inspection."""
        if self.in_redirect_script:
            self.redirect_script += data
        if self.in_directory_script:
            self.directory_script += data
        if self.in_article_h1:
            self.article_h1 += data
        if self.article_depth:
            self.article_text_len += len(data.strip())


class DocumentationSourceTest(unittest.TestCase):
    """Verify bilingual source parity, navigation config, links, images, and anchors."""

    @classmethod
    def setUpClass(cls):
        cls.config = load_mkdocs_config()
        cls.sources = sorted(
            path for path in CONTENT_DIR.rglob("*.md")
            if not path.name.endswith(".en.md")
        )

    def test_every_document_has_an_english_translation(self):
        """Prevent silent Chinese fallback when a new documentation page is added."""
        for source in self.sources:
            with self.subTest(source=source.relative_to(ROOT)):
                translation = source.with_suffix(".en.md")
                self.assertTrue(translation.is_file(), str(translation))
                self.assertNotEqual(source.read_text(encoding="utf-8"), translation.read_text(encoding="utf-8"))

    def test_translations_preserve_public_options_and_artifact_paths(self):
        """Translation must not rename CLI options or literal generated artifact files."""
        for source in self.sources:
            original = source.read_text(encoding="utf-8")
            translation = source.with_suffix(".en.md").read_text(encoding="utf-8")
            references = set(re.findall(r"(?<![\w-])--[a-z][a-z0-9_-]+", original))
            for token in re.findall(r"(?<!`)`([^`\n]+)`(?!`)", original):
                if re.fullmatch(r"(?:[\w.{}-]+/)+[\w.{}-]+\.(?:md|py|yaml|yml|json|txt|sh|toml)", token):
                    references.add(token)
            for reference in references:
                with self.subTest(source=source.relative_to(ROOT), reference=reference):
                    self.assertIn(reference, translation)

    def test_mkdocs_navigation_translations_and_redirects_match_sources(self):
        """Keep nav, nav_translations, and redirects synchronized with docs/."""
        nav_list = list(nav_pages(self.config["nav"]))
        expected = ["index.md", *(p.relative_to(DOCS_DIR).as_posix() for p in self.sources)]
        self.assertEqual(len(nav_list), len(set(nav_list)))
        self.assertCountEqual(nav_list, expected)

        labels = set(nav_labels(self.config["nav"]))
        i18n = plugin_config(self.config, "i18n")
        en_lang = next(lang for lang in i18n["languages"] if lang["locale"] == "en")
        stale = set(en_lang["nav_translations"]) - labels
        self.assertEqual(stale, set(), f"Unused nav_translations in mkdocs.yml: {sorted(stale)}")

        redirects = plugin_config(self.config, "redirects").get("redirect_maps", {})
        for old, new in redirects.items():
            with self.subTest(redirect=old):
                self.assertTrue((DOCS_DIR / new).is_file(), f"Missing redirect target: {new}")

    def test_markdown_pages_have_single_h1_matching_headings_and_valid_links(self):
        """Verify H1 uniqueness, zh/en heading parity, link targets, images, and anchors."""
        anchor_cache = {}
        for source in [DOCS_DIR / "index.md", *self.sources]:
            translation = source.with_suffix(".en.md")
            zh_body = strip_fences(source.read_text(encoding="utf-8"))
            en_body = strip_fences(translation.read_text(encoding="utf-8"))
            if source != DOCS_DIR / "index.md":
                zh_levels = [len(m.group(1)) for m in re.finditer(r"^(#{1,4})\s+", zh_body, re.MULTILINE)]
                en_levels = [len(m.group(1)) for m in re.finditer(r"^(#{1,4})\s+", en_body, re.MULTILINE)]
                self.assertEqual(zh_levels, en_levels, source.relative_to(ROOT))

            for page_path, body in ((source, zh_body), (translation, en_body)):
                with self.subTest(page=page_path.relative_to(ROOT)):
                    h1s = re.findall(r"^# .+$", body, re.MULTILINE)
                    self.assertEqual(len(h1s), 1, f"Expected 1 H1 in {page_path}: {h1s}")
                    for match in re.finditer(r"(!?)\[[^\]]*\]\(([^)]+)\)", body):
                        is_image, raw = match.group(1), match.group(2).strip().split()[0]
                        if raw.startswith(("http://", "https://", "mailto:")):
                            continue
                        if page_path.name.endswith(".en.md") and not is_image:
                            self.assertNotIn(".en.md", raw, f"Use .md in English internal link: {raw}")
                        rel, frag = (raw.split("#", 1) + [""])[:2]
                        target = page_path if not rel else (page_path.parent / rel).resolve()
                        if not is_image and page_path.name.endswith(".en.md") and rel and target.suffix == ".md":
                            candidate = target.with_suffix(".en.md")
                            if candidate.is_file():
                                target = candidate
                        self.assertTrue(target.exists(), f"Missing target {raw} in {page_path}")
                        if frag and target.suffix == ".md":
                            ids = anchor_cache.setdefault(target, collect_markdown_anchors(target))
                            self.assertIn(frag, ids, f"Missing anchor #{frag} in {target} (from {page_path})")

    def test_readmes_reference_existing_files_and_doc_pages(self):
        """Ensure root READMEs link to real repository files and published documentation pages."""
        for name in ("README.zh.md", "README.en.md"):
            readme = ROOT / name
            body = strip_fences(readme.read_text(encoding="utf-8"))
            for match in re.finditer(r"\[[^\]]*\]\(([^)]+)\)", body):
                url = match.group(1).strip()
                with self.subTest(readme=name, url=url):
                    if url.startswith("https://ucagent.open-verify.cc/"):
                        sub = url.removeprefix("https://ucagent.open-verify.cc/")
                        is_en = sub == "en/" or sub.startswith("en/")
                        sub = sub.removeprefix("en/").split("#", 1)[0].strip("/")
                        if not sub:
                            self.assertTrue((DOCS_DIR / ("index.en.md" if is_en else "index.md")).is_file())
                        else:
                            suffix = ".en.md" if is_en else ".md"
                            self.assertTrue((DOCS_DIR / (sub + suffix)).is_file(), sub + suffix)
                    elif not url.startswith(("http://", "https://", "#")):
                        rel = url.split("#", 1)[0].lstrip("/")
                        self.assertTrue((ROOT / rel).exists(), f"Missing link target {url} in {name}")


@unittest.skipUnless(importlib.util.find_spec("mkdocs"), "Install docs/requirements-docs.txt")
class DocumentationLanguagesTest(unittest.TestCase):
    """Exercise rendered MkDocs site navigation, images, anchors, redirects, and search."""

    @classmethod
    def setUpClass(cls):
        """Reuse a CI build or build the actual site in a temporary directory."""
        modules = (
            "material", "pymdownx", "mdx_truly_sane_lists", "mkdocs_static_i18n",
            "mermaid2", "mkdocs_minify_plugin", "mkdocs_git_revision_date_localized_plugin",
            "mkdocs_glightbox", "mkdocs_redirects",
        )
        missing = [name for name in modules if importlib.util.find_spec(name) is None]
        if missing:
            raise unittest.SkipTest("Install docs/requirements-docs.txt; missing: " + ", ".join(missing))
        from mkdocs.config import load_config

        cls.config = load_config(str(ROOT / "mkdocs.yml"))
        configured_site = os.environ.get("UCAGENT_DOCS_SITE_DIR")
        if configured_site:
            cls.site = Path(configured_site).resolve()
        else:
            temporary = tempfile.TemporaryDirectory(prefix="ucagent-docs-test-")
            cls.addClassCleanup(temporary.cleanup)
            cls.site = Path(temporary.name)
            result = subprocess.run(
                [sys.executable, "-m", "mkdocs", "build", "-f", "mkdocs.yml", "--strict", "--site-dir", str(cls.site)],
                cwd=ROOT, capture_output=True, text=True, timeout=180,
            )
            if result.returncode:
                raise AssertionError(result.stdout + result.stderr)
        cls.sources = sorted(
            path for path in CONTENT_DIR.rglob("*.md")
            if not path.name.endswith(".en.md")
        )
        cls.pages = {}
        for source in [DOCS_DIR / "index.md", *cls.sources]:
            relative = source.relative_to(DOCS_DIR)
            output = relative.with_suffix("") / "index.html" if relative.name != "index.md" else Path("index.html")
            for locale, prefix in (("zh", Path()), ("en", Path("en"))):
                target = prefix / output
                if not (cls.site / target).is_file():
                    raise AssertionError(f"Missing {locale} page: {target}")
                cls.pages[target.as_posix()] = Page(cls.site / target)

    def resolve(self, source, target):
        """Resolve a built relative URL under the GitHub Pages project prefix."""
        parsed = urlsplit(urljoin("https://xs-mlvp.github.io/UCAgent/" + source, target))
        if parsed.netloc != "xs-mlvp.github.io" or not parsed.path.startswith("/UCAgent/"):
            return None, None
        path = unquote(parsed.path.removeprefix("/UCAgent/"))
        if path.endswith("/") or not path:
            path += "index.html"
        return path, unquote(parsed.fragment)

    def test_three_sections_and_guide_local_navigation(self):
        """The logo preserves language, and the sidebar stays within the active guide."""
        self.assertCountEqual(list(nav_pages(self.config.nav)), [
            "index.md", *(p.relative_to(DOCS_DIR).as_posix() for p in self.sources)
        ])
        for prefix in ("", "en/"):
            home = prefix + "content/00_index/index.html"
            tabs = [prefix + f"content/{slug}/index.html" for slug in (
                "01_start/05_architecture", "user", "03_develop/00_index"
            )]
            sections = [[home]] + [
                [prefix + source.removesuffix(".md") + "/index.html" for source in nav_pages([entry])]
                for entry in self.config.nav[2:]
            ]
            for pages in sections:
                for path in pages:
                    with self.subTest(page=path):
                        page = self.pages[path]
                        self.assertEqual(self.resolve(path, page.logo)[0], home)
                        links = [(self.resolve(path, href)[0], current) for href, current in page.tabs]
                        self.assertEqual([url for url, _ in links], tabs)
                        self.assertEqual([url for url, current in links if current],
                                         [] if path == home else [pages[0]])
                        if pages[0] in tabs[1:]:
                            sidebar = {self.resolve(path, href)[0] for href in page.sidebar_links}
                            self.assertEqual(sidebar, set(pages))

    def test_language_switch_preserves_the_current_page(self):
        """Every page must link to both corresponding locales, including homepages."""
        for path, page in self.pages.items():
            with self.subTest(page=path):
                english = path.startswith("en/")
                self.assertEqual(page.language, "en" if english else "zh")
                base = path.removeprefix("en/")
                self.assertEqual(set(page.alternates), {"zh", "en"})
                for locale, target in page.alternates.items():
                    expected = ("en/" if locale == "en" else "") + base
                    self.assertEqual(self.resolve(path, target)[0], expected)
                    self.assertEqual(page.language_controls[locale].get("aria-current"),
                                     "true" if locale == page.language else None)

    def test_homepages_open_their_documentation_automatically(self):
        """Root locale detection must not race a refresh; explicit English stays fixed."""
        root = self.pages["index.html"]
        english = self.pages["en/index.html"]
        self.assertTrue(root.redirect_script.strip())
        self.assertIsNone(root.refresh)
        self.assertFalse(english.redirect_script)
        for path, refresh in (("index.html", root.noscript_refresh),
                              ("en/index.html", english.refresh)):
            with self.subTest(page=path):
                self.assertIsNotNone(refresh)
                delay, destination = refresh.split("; url=", 1)
                self.assertEqual(delay, "0")
                self.assertEqual(self.resolve(path, destination)[0],
                                 "en/content/00_index/index.html")

    @unittest.skipUnless(shutil.which("node"), "Node.js is required to execute the browser redirect")
    def test_root_redirect_uses_the_first_preferred_browser_language(self):
        """Execute the rendered script for Chinese variants, other locales, and fallbacks."""
        cases = [
            ({"languages": [locale], "language": locale}, "")
            for locale in ("zh", "zh-CN", "zh-TW", "zh-HK", "zh-SG",
                           "zh-Hans", "zh-Hant-TW", "ZH-cn")
        ] + [
            ({"languages": [locale], "language": locale}, "en/")
            for locale in ("en-US", "en", "ja-JP", "fr-FR", "zhx")
        ] + [
            ({"languages": ["en-US", "zh-CN"], "language": "zh-CN"}, "en/"),
            ({"languages": ["zh-TW", "en-US"], "language": "en-US"}, ""),
            ({"languages": [], "language": "zh-CN"}, ""),
            ({"language": "zh-Hant"}, ""),
            ({"languages": [], "language": "en-US"}, "en/"),
            ({}, "en/"),
        ]
        script = self.pages["index.html"].redirect_script
        result = subprocess.run(
            [shutil.which("node"), "-e", """
                const vm = require('node:vm');
                const input = JSON.parse(require('node:fs').readFileSync(0, 'utf8'));
                const results = input.cases.map(([navigator]) => {
                    let destination;
                    vm.runInNewContext(input.script, {
                        navigator,
                        window: {location: {
                            search: '?from=home',
                            hash: '#section',
                            replace: value => { destination = value; }
                        }}
                    });
                    return destination;
                });
                process.stdout.write(JSON.stringify(results));
            """],
            input=json.dumps({"script": script, "cases": cases}),
            capture_output=True, text=True, timeout=20, check=True,
        )
        destinations = json.loads(result.stdout)
        self.assertEqual(len(destinations), len(cases))
        for (navigator, prefix), destination in zip(cases, destinations):
            with self.subTest(navigator=navigator):
                self.assertIsInstance(destination, str)
                self.assertEqual(self.resolve("index.html", destination),
                                 (prefix + "content/00_index/index.html", "section"))
                self.assertEqual(urlsplit(destination).query, "from=home")

    def test_internal_links_images_and_article_anchors_exist(self):
        """Resolve rendered links and images in both languages at nested depths."""
        self.assertTrue((self.site / "404.html").is_file())
        for path, page in self.pages.items():
            for link in page.links:
                target, fragment = self.resolve(path, link)
                if target is None:
                    continue
                with self.subTest(page=path, link=link):
                    self.assertTrue((self.site / target).is_file(), target)
                    if fragment and link in page.article_links and target in self.pages:
                        self.assertIn(fragment, self.pages[target].ids)

    def test_rendered_articles_preserve_images_headings_and_content(self):
        """Guard against empty renders or plugins dropping <img> elements (e.g. glightbox/selectolax)."""
        for source in [DOCS_DIR / "index.md", *self.sources]:
            relative = source.relative_to(DOCS_DIR)
            output = relative.with_suffix("") / "index.html" if relative.name != "index.md" else Path("index.html")
            for md_file, prefix in ((source, Path()), (source.with_suffix(".en.md"), Path("en"))):
                html_path = (prefix / output).as_posix()
                page = self.pages[html_path]
                body = strip_fences(md_file.read_text(encoding="utf-8"))
                with self.subTest(page=html_path):
                    self.assertGreater(page.article_text_len, 0)
                    self.assertTrue(page.article_h1.strip())
                    rendered_images = {
                        self.resolve(html_path, src)[0] for src in page.article_images
                    }
                    expected_images = {
                        (md_file.parent / match.group(1).strip().split()[0]).resolve().relative_to(DOCS_DIR).as_posix()
                        for match in re.finditer(r"!\[[^\]]*\]\(([^)]+)\)", body)
                    }
                    self.assertTrue(expected_images <= rendered_images,
                                    f"Missing rendered images in {html_path}: {expected_images - rendered_images}")

    @unittest.skipUnless(shutil.which("node"), "Node.js is required to execute URL normalization")
    def test_directory_urls_normalize_before_resolving_navigation(self):
        """Slashless directory pages must keep relative links in the same section."""
        page_path = "en/content/01_start/01_modes_overview/index.html"
        script = self.pages[page_path].directory_script
        self.assertTrue(script.strip())
        self.assertFalse(Page(self.site / "404.html").directory_script)
        for path, page in self.pages.items():
            with self.subTest(page=path):
                self.assertEqual(page.directory_script, script)
                html = (self.site / path).read_text(encoding="utf-8")
                self.assertLess(html.index("uc-directory-url"),
                                html.index('<link '))
        paths = [
            prefix + locale + "/content/01_start/01_modes_overview" + suffix
            for prefix in ("", "/UCAgent")
            for locale in ("", "/en")
            for suffix in ("", "/", "/index.html")
        ]
        result = subprocess.run(
            [shutil.which("node"), "-e", """
                const vm = require('node:vm');
                const input = JSON.parse(require('node:fs').readFileSync(0, 'utf8'));
                const results = input.paths.map(pathname => {
                    const state = {preserved: true};
                    let replacements = 0;
                    let destination = pathname + '?from=nav#normal-mode';
                    const history = {state, replaceState: (value, title, url) => {
                        if (value !== state) throw new Error('History state changed');
                        replacements++;
                        destination = url;
                    }};
                    vm.runInNewContext(input.script, {window: {history, location: {
                        pathname, search: '?from=nav', hash: '#normal-mode'
                    }}});
                    return {destination, replacements, next: new URL('../02_normal_mode/',
                        'https://docs.example.test' + destination).pathname};
                });
                process.stdout.write(JSON.stringify(results));
            """],
            input=json.dumps({"script": script, "paths": paths}),
            capture_output=True, text=True, timeout=20, check=True,
        )
        results = json.loads(result.stdout)
        self.assertEqual(len(results), len(paths))
        for path, actual in zip(paths, results):
            with self.subTest(path=path):
                directory = path.removesuffix("index.html").rstrip("/") + "/"
                expected = path if path.endswith("index.html") else directory
                self.assertEqual(actual["destination"], expected + "?from=nav#normal-mode")
                self.assertEqual(actual["replacements"], int(path != expected))
                self.assertEqual(actual["next"],
                                 directory.rsplit("/", 2)[0] + "/02_normal_mode/")

    def test_english_article_links_remain_in_english(self):
        """Translated Markdown links must stay within the English document tree."""
        for path, page in self.pages.items():
            if not path.startswith("en/"):
                continue
            for link in page.article_links:
                target, _ = self.resolve(path, link)
                if target is None:
                    continue
                with self.subTest(page=path, link=link):
                    self.assertFalse(target.endswith((".en.md", ".en/index.html")), target)
                    if target in self.pages:
                        self.assertTrue(target.startswith("en/"), target)

    def test_search_contains_both_languages(self):
        """Search must index actual English and Chinese content and page URLs."""
        index = json.loads((self.site / "search/search_index.json").read_text())
        # Material segments Chinese at build time; lunr.zh breaks its worker.
        self.assertEqual(index["config"]["lang"], ["en"])
        entries = index["docs"]
        for prefix in ("", "en/"):
            location = prefix + "content/01_start/00_installation/"
            matching = [entry for entry in entries if entry["location"].split("#")[0] == location]
            self.assertTrue(matching, location)
            text = " ".join(entry["text"] for entry in matching)
            self.assertIn("pip install", text)
            source = CONTENT_DIR / "01_start" / ("00_installation.en.md" if prefix else "00_installation.md")
            title = re.search(r"^# (.+)$", source.read_text(encoding="utf-8"), re.MULTILINE).group(1)
            self.assertIn(title, [entry["title"].replace(chr(0x200B), "") for entry in matching])

    def test_redirects_preserve_existing_document_urls(self):
        """Historical Chinese document URLs must redirect to their current pages."""
        redirects = self.config.plugins["redirects"].config["redirect_maps"]
        for old, new in redirects.items():
            path = str(Path(old).with_suffix("") / "index.html")
            page = Page(self.site / path)
            destination = str(Path(new).with_suffix("") / "index.html")
            self.assertTrue(any(self.resolve(path, link)[0] == destination for link in page.links), path)


@unittest.skipUnless(
    shutil.which("make") and shutil.which("pandoc"),
    "Make and Pandoc are required to validate PDF outputs",
)
class DocumentationPdfTest(unittest.TestCase):
    """Validate Pandoc handbook assembly, section outlines, links, and image paths."""

    def test_pdfs_follow_their_own_guide_in_site_order(self):
        """Each guide starts with its own overview, links across guides, and resolves images."""
        config = load_mkdocs_config()
        result = subprocess.run(
            ["make", "--no-print-directory", "-Bn", "pdf"], cwd=ROOT,
            capture_output=True, text=True, check=True, timeout=20,
        )
        commands = [shlex.split(line) for line in result.stdout.splitlines() if line.startswith("pandoc ")]
        self.assertEqual([cmd[-1] for cmd in commands], ["ucagent-user-guide.pdf", "ucagent-developer-guide.pdf"])
        guides = [next(iter(section.values())) for section in config["nav"][3:]]
        for command, guide in zip(commands, guides, strict=True):
            chapters = ["docs/" + path for path in nav_pages(guide)]
            self.assertEqual([arg for arg in command if arg.endswith(".md")], chapters)
            if not shutil.which("pandoc-crossref"):
                continue
            # Inspect the actual filters' outline without requiring a TeX installation.
            engine = next(i for i, arg in enumerate(command) if arg.startswith("--pdf-engine="))
            rendered = subprocess.run(
                [*command[:engine], "--to=html", "--wrap=none"], cwd=ROOT,
                capture_output=True, text=True, check=True, timeout=30,
            )
            headings = re.findall(r"<h1\b[^>]*>([^<]+)</h1>", rendered.stdout)
            title = re.search(r"^# (.+)$", (ROOT / chapters[0]).read_text(encoding="utf-8"), re.MULTILINE).group(1)
            self.assertEqual(headings, [title, *(next(iter(item)) for item in guide[1:])])
            if guide is guides[0]:
                # Each ToffeeUT group should lead to its own pages, below the application.
                apps = next(entry["03 应用与工作流"] for entry in guide if "03 应用与工作流" in entry)
                hub = next(entry["ToffeeUT 单元验证"] for entry in apps if "ToffeeUT 单元验证" in entry)
                outline = re.findall(r'<h([234])\b[^>]*>([^<]+)</h\1>', rendered.stdout)
                start = outline.index(("2", "ToffeeUT 单元验证")) + 1
                end = next(i for i in range(start, len(outline)) if outline[i][0] == "2")
                expected = []
                for group in hub[1:]:
                    name, pages = next(iter(group.items()))
                    expected.append(("3", name))
                    for page in nav_pages(pages):
                        heading = re.search(r"^# (.+)$", (DOCS_DIR / page).read_text(encoding="utf-8"), re.MULTILINE)
                        expected.append(("4", heading[1]))
                self.assertEqual(outline[end - len(expected):end], expected)
            other = guides[1] if guide is guides[0] else guides[0]
            overview = next(nav_pages(other)).removesuffix(".md") + "/"
            self.assertIn(f'href="{config["site_url"]}{overview}"', rendered.stdout)
            ids = set(re.findall(r'\bid="([^"]+)"', rendered.stdout))
            self.assertFalse(set(re.findall(r'href="#([^"]+)"', rendered.stdout)) - ids)
            for src in re.findall(r'<img\b[^>]*\bsrc="([^"]+)"', rendered.stdout):
                self.assertTrue((ROOT / src).is_file(), src)


if __name__ == "__main__":
    unittest.main()
