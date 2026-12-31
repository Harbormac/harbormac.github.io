#!/usr/bin/env python3
"""Builds Portnaut's website from src/ into docs/, the folder GitHub Pages publishes, then checks it.

    python3 src/build.py

Each page in src/pages/ starts with its settings in a comment:

    <!--page
    {"path": "/download/", "title": "...", "description": "...", "jsonld": [...]}
    -->

and the rest is the page's <main> content. The script puts every page in src/layout.html, fills in
the placeholders below, writes docs/<path>index.html, the sitemap, robots.txt, llms.txt and the assets, and
then checks what search engines and visitors rely on: one <h1> per page, unique titles and
descriptions of a sensible length, alt text and dimensions on every image, internal links and anchors
that resolve, structured data that parses, a Download button that gives the right file, and a new
date on every page whose text changed. It stops with a list of problems if any check fails.

To move to a custom domain, change SITE and rebuild.
"""
import datetime, difflib, hashlib, html, json, os, re, shutil, subprocess, sys, urllib.error, urllib.request
from html.parser import HTMLParser

SITE = "https://portnaut.com"
VERSION = "0.15.2"
# The day VERSION was released. Pages that show the version count as changed on this day.
RELEASE_DATE = "2026-12-23"
RELEASES_URL = "https://github.com/BuiltByArgo/Portnaut/releases"
DOWNLOAD_URL = "https://github.com/BuiltByArgo/Portnaut/releases/latest"
# The zip itself, for the Download button. Publish the release on GitHub before the site: until then this address doesn't exist.
ZIP_URL = "%s/download/%s/Portnaut-%s.zip" % (RELEASES_URL, VERSION, VERSION)
SOURCE_URL = "https://github.com/BuiltByArgo/Portnaut"
KOFI_URL = "https://ko-fi.com/A2H229BWWV"
SUPPORT_EMAIL = "builtbyargo@proton.me"
ZIP_SHA256 = "dd8bc70ee10892f97d4701cd8abdc0e4b3b128127c88c516e4dbdd63ca1eca91"
ZIP_SIZE = "5.0 MB"
# Google Search Console's HTML-tag verification code, once there is one (only the content="…" value).
GOOGLE_VERIFICATION = ""

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(ROOT, "src")
OUT = os.path.join(ROOT, "docs")
# A page needs a new date once this many of its words have changed. A corrected typo or label doesn't.
DATED_CHANGE = 10
RELEASE_ASSETS = os.path.join(os.path.dirname(ROOT), "portnaut-release", "release-assets")
# Pages that were removed or merged: the old address forwards at once, and names the new one as
# canonical, which Google treats as a redirect (GitHub Pages can't send real ones). No page may link
# to an old address.
REDIRECTS = {
    "/guides/macbook-air-pc-games/": "/faq/#macbook-air",
    "/guides/macbook-neo-pc-games/": "/faq/#macbook-neo",
    "/guides/windows-emulator-for-mac/": "/guides/play-pc-games-on-mac/#other-ways",
}
REDIRECT_PAGE = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>Moved – Portnaut</title>
<link rel="canonical" href="{site}{path}">
<meta http-equiv="refresh" content="0; url={target}">
</head>
<body>
<p>This page has moved: <a href="{target}">{site}{target}</a>.</p>
</body>
</html>
"""
# Short versions of the nodes the home page defines in full. A page that refers to one of them carries
# its stub, because search engines read each page's structured data on its own.
STUBS = {
    "/#builtbyargo": {"@type": "Organization", "name": "Built by Argo", "url": "{{site}}/about/",
                      "logo": {"@type": "ImageObject", "url": "{{site}}/built-by-argo.png"}, "sameAs": ["https://github.com/BuiltByArgo", "{{kofi_url}}"]},
    "/#website": {"@type": "WebSite", "url": "{{site}}/", "name": "Portnaut", "publisher": {"@id": "{{site}}/#builtbyargo"}},
    "/#app": {"@type": "SoftwareApplication", "name": "Portnaut", "url": "{{site}}/", "applicationCategory": "GameApplication",
              "operatingSystem": "macOS 14.6 or later on Apple silicon", "softwareVersion": "{{version}}", "downloadUrl": "{{zip_url}}",
              "isAccessibleForFree": True, "license": "https://opensource.org/license/mit",
              "offers": {"@type": "Offer", "price": "0", "priceCurrency": "EUR"}, "author": {"@id": "{{site}}/#builtbyargo"}},
}
SHOT_SIZES = {"library": (1600, 1166), "bottles": (1600, 1166), "game-settings": (1600, 1166),
              "snapshots": (1600, 1166), "component-updates": (1600, 1166)}
# The part of a screenshot the text is about, cut out so it can be read. One size each.
CROP_SIZES = {"crop-graphics": (860, 464), "crop-game-settings": (860, 583),
              "crop-snapshots": (860, 274), "crop-components": (1104, 378)}
# Whole-window screenshots with made-up games get a line under them that says so. Crops don't: the home page shows them below the library picture and its line.
SAMPLE_GAMES = {"library", "game-settings", "snapshots"}
SAMPLE_CAPTION = '<p class="shot-caption">Portnaut 0.15.2, shown with sample games.</p>'


def shot(match):
    """{{shot name "alt text"}} or {{shot name "alt text" eager}}: a screenshot at 800 and 1600 px, linked to its largest size."""
    name, alt, eager = match.group(1), match.group(2), bool(match.group(3))
    if name in CROP_SIZES:
        width, height = CROP_SIZES[name]
        return ('<a class="shot-link" href="/assets/%s-%d.jpg"><picture><source type="image/webp" srcset="/assets/%s-%d.webp"><img class="shot" src="/assets/%s-%d.jpg" '
                'width="%d" height="%d" alt="%s" loading="lazy" decoding="async"></picture></a>'
                % (name, width, name, width, name, width, width, height, html.escape(alt, quote=True)))
    width, height = SHOT_SIZES[name]
    loading = 'loading="eager" fetchpriority="high"' if eager else 'loading="lazy"'
    sizes = "(max-width: 1080px) 100vw, 1040px"
    # WebP for browsers that take it (about a third of the JPEG's size), JPEG for the rest.
    return ('<a class="shot-link" href="/assets/%s-1600.jpg"><picture><source type="image/webp" srcset="/assets/%s-800.webp 800w, /assets/%s-1600.webp 1600w" sizes="%s">'
            '<img class="shot" src="/assets/%s-1600.jpg" srcset="/assets/%s-800.jpg 800w, /assets/%s-1600.jpg 1600w" '
            'sizes="%s" width="%d" height="%d" alt="%s" %s decoding="async"></picture></a>%s'
            % (name, name, name, sizes, name, name, name, sizes, width, height, html.escape(alt, quote=True), loading,
               SAMPLE_CAPTION if name in SAMPLE_GAMES else ""))


def fill(text, values):
    for key, value in values.items():
        text = text.replace("{{%s}}" % key, value)
    return text


def read_pages():
    pages = []
    for name in sorted(os.listdir(os.path.join(SRC, "pages"))):
        if not name.endswith(".html"):
            continue
        text = open(os.path.join(SRC, "pages", name), encoding="utf-8").read()
        match = re.match(r"\s*<!--page\s*(\{.*?\})\s*-->\s*", text, re.S)
        if not match:
            sys.exit("%s has no <!--page {...} --> settings" % name)
        meta = json.loads(match.group(1))
        meta["file"] = name
        meta["body"] = text[match.end():]
        pages.append(meta)
    return pages


def own_date(page):
    """The page's own date of change: its structured data's dateModified, or "modified" in its settings."""
    found = re.search(r'"dateModified": "(\d{4}-\d\d-\d\d)"', json.dumps(page.get("jsonld", [])))
    return found.group(1) if found else page.get("modified")


def modified(page):
    """The page's date in the sitemap: its own, or the release date if it shows the version and that is newer."""
    if "{{version}}" in page["body"] + page["description"]:
        return max(filter(None, [own_date(page), RELEASE_DATE]))
    return own_date(page)


def build():
    if os.path.exists(OUT):
        shutil.rmtree(OUT)
    os.makedirs(os.path.join(OUT, "assets"))
    css = open(os.path.join(SRC, "style.css"), "rb").read()
    open(os.path.join(OUT, "assets", "style.css"), "wb").write(css)
    for name in os.listdir(os.path.join(SRC, "assets", "generated")):
        shutil.copy2(os.path.join(SRC, "assets", "generated", name), os.path.join(OUT, "assets", name))
    # Files that must sit at the site's root as they are, such as search engines' verification files.
    for name in os.listdir(os.path.join(SRC, "root")):
        shutil.copy2(os.path.join(SRC, "root", name), os.path.join(OUT, name))
    layout = open(os.path.join(SRC, "layout.html"), encoding="utf-8").read()
    common = {"site": SITE, "version": VERSION, "download_url": DOWNLOAD_URL, "zip_url": ZIP_URL, "releases_url": RELEASES_URL, "source_url": SOURCE_URL,
              "kofi_url": KOFI_URL, "support_email": SUPPORT_EMAIL, "zip_sha256": ZIP_SHA256, "zip_size": ZIP_SIZE,
              "release_date": "%d %s" % (int(RELEASE_DATE[8:]), datetime.date.fromisoformat(RELEASE_DATE).strftime("%B %Y"))}
    pages = read_pages()
    for page in pages:
        path = page["path"]
        body = re.sub(r'\{\{shot ([\w-]+) "(.*?)"( eager)?\}\}', shot, page["body"])
        body = fill(body, common)
        jsonld = list(page.get("jsonld", []))
        if page.get("faq"):
            # FAQPage data from the page's own <details> questions, so the two never differ.
            def plain(fragment):
                return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", "", fragment))).strip()
            questions = re.findall(r"<details[^>]*>\s*<summary>(.*?)</summary>(.*?)</details>", body, re.S)
            node = {"@type": "FAQPage", "mainEntity": [
                {"@type": "Question", "name": plain(q), "acceptedAnswer": {"@type": "Answer", "text": plain(a)}} for q, a in questions]}
            if path == "/faq/":
                node.update({"@id": "{{site}}/faq/#page", "url": "{{site}}/faq/", "isPartOf": {"@id": "{{site}}/#website"}})
            jsonld.append(node)
        # Add a stub for every node the page refers to but doesn't define (stubs can refer to each other).
        while True:
            text = json.dumps(jsonld)
            missing = [key for key in STUBS if '"{{site}}%s"' % key in text
                       and not any(node.get("@id") == "{{site}}" + key for node in jsonld)]
            if not missing:
                break
            jsonld += [dict({"@id": "{{site}}" + key}, **STUBS[key]) for key in missing]
        graph = {"@context": "https://schema.org", "@graph": jsonld}
        values = dict(common)
        values.update({
            "title": html.escape(fill(page["title"], common)),
            "social_title": html.escape(fill(page.get("social_title", page["title"]), common)),
            "description": html.escape(fill(page["description"], common), quote=True),
            "canonical": SITE + (path if path != "/404.html" else "/"),
            "robots": "noindex" if page.get("noindex") else "index, follow, max-image-preview:large",
            # Link-preview card: the site's own, unless the page names one (1200x630, like the default).
            "image": page.get("image", "/assets/og-image.png"),
            "image_alt": html.escape(page.get("image_alt", "Portnaut: play Windows games on your Mac. An astronaut on a moon looks up at a planet shaped like a game controller"), quote=True),
            "verification": ('<meta name="google-site-verification" content="%s">\n' % GOOGLE_VERIFICATION) if GOOGLE_VERIFICATION else "",
            "css_version": hashlib.sha256(css).hexdigest()[:10],
            "jsonld": fill(json.dumps(graph, indent=1, ensure_ascii=False), common),
            "body": body.strip(),
        })
        out = fill(layout, values)
        if not jsonld:
            out = re.sub(r'<script type="application/ld\+json">\s*\{.*?\}\s*</script>\n', "", out, flags=re.S)
        if path == "/404.html":
            # A missing page has no address of its own to name as canonical.
            out = out.replace('<link rel="canonical" href="%s/">\n' % SITE, "").replace('<meta property="og:url" content="%s/">\n' % SITE, "")
        # Mark the current page in the main navigation.
        out = out.replace('<li><a href="%s">' % path, '<li><a href="%s" aria-current="page">' % path, 1)
        target = os.path.join(OUT, "404.html") if path == "/404.html" else os.path.join(OUT, path.strip("/"), "index.html")
        os.makedirs(os.path.dirname(target), exist_ok=True)
        open(target, "w", encoding="utf-8").write(out)
        page["output"] = target
    for old, target in REDIRECTS.items():
        folder = os.path.join(OUT, old.strip("/"))
        os.makedirs(folder, exist_ok=True)
        open(os.path.join(folder, "index.html"), "w", encoding="utf-8").write(
            REDIRECT_PAGE.format(site=SITE, path=target.partition("#")[0], target=target))
    urls = "".join("  <url><loc>%s%s</loc>%s</url>\n" % (SITE, p["path"], "<lastmod>%s</lastmod>" % modified(p) if modified(p) else "")
                   for p in pages if not p.get("noindex"))
    open(os.path.join(OUT, "sitemap.xml"), "w").write(
        '<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n%s</urlset>\n' % urls)
    open(os.path.join(OUT, "robots.txt"), "w").write("User-agent: *\nAllow: /\n\nSitemap: %s/sitemap.xml\n" % SITE)
    # llms.txt: the site's pages as a short Markdown index, for AI assistants that read one.
    listed = [p for p in pages if not p.get("noindex")]
    def entry(p):
        return "- [%s](%s%s): %s" % (fill(p.get("social_title", p["title"]), common), SITE, p["path"], fill(p["description"], common))
    groups = [("Portnaut", [p for p in listed if not p["path"].startswith("/guides/") and p["path"] != "/games/"]),
              ("Games", [p for p in listed if p["path"] == "/games/" or p["file"].startswith("06-game-")]),
              ("Guides", [p for p in listed if p["path"].startswith("/guides/") and not p["file"].startswith("06-game-")])]
    open(os.path.join(OUT, "llms.txt"), "w", encoding="utf-8").write(
        "# Portnaut\n\n> Portnaut is a free, open-source Mac app for playing Windows PC games on Apple silicon through Wine. "
        "It sets up Steam, the EA app, Ubisoft Connect, Battle.net, the Rockstar Games Launcher, GOG Galaxy and Amazon Games, "
        "and picks a graphics renderer (DXMT, D3DMetal, DXVK or Wine's own) for each game. Version %s, public beta, by Built by Argo.\n\n"
        "Source code: %s (MIT licence). Release notes: %s/whats-new/\n\n"
        "Needs a Mac with Apple silicon (M1 or later), macOS 14.6 or later and Rosetta. Portnaut is not notarized by Apple yet, "
        "so macOS stops it the first time: %s/download/#open-anyway\n\n"
        "Games with kernel-level anti-cheat don't run. Pages say what was tested with Portnaut and what comes from players' reports.\n\n"
        "## What has been tested\n\n"
        "- Tested most: Assassin's Creed III Remastered through Ubisoft Connect, on an M4 Pro, in October 2026, with an earlier version.\n"
        "- Other launchers: up to their sign-in page. The EA app needs a few extra steps for that in 0.15.2; see its guide.\n"
        "- The Epic Games Launcher opens, but can't install games under Wine yet (error DP-06).\n"
        "- GTA V, Red Dead Redemption 2 and the Metaphor: ReFantazio demo were played by others on Macs, as recorded in Highball's "
        "compatibility database, not yet through Portnaut.\n\n%s"
        % (VERSION, SOURCE_URL, SITE, SITE, "\n".join("## %s\n\n%s\n" % (name, "\n".join(entry(p) for p in group)) for name, group in groups if group)))
    # Plain files: GitHub Pages must not run them through Jekyll.
    open(os.path.join(OUT, ".nojekyll"), "w").close()
    return pages


class Page(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.h1 = 0
        self.ids, self.links, self.images, self.jsonld = set(), [], [], []
        self.title = self.description = ""
        self._in_title = self._in_jsonld = False

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if "id" in a:
            self.ids.add(a["id"])
        if tag == "h1":
            self.h1 += 1
        elif tag == "a" and "href" in a:
            self.links.append(a["href"])
        elif tag == "img":
            self.images.append(a)
        elif tag == "title":
            self._in_title = True
        elif tag == "meta" and a.get("name") == "description":
            self.description = a.get("content", "")
        elif tag == "script" and a.get("type") == "application/ld+json":
            self._in_jsonld = True
            self.jsonld.append("")

    def handle_endtag(self, tag):
        if tag == "title":
            self._in_title = False
        elif tag == "script":
            self._in_jsonld = False

    def handle_data(self, data):
        if self._in_title:
            self.title += data
        if self._in_jsonld:
            self.jsonld[-1] += data


def check_release():
    """The download page's size and checksum must be those of the zip for VERSION."""
    name = "Portnaut-%s.zip" % VERSION
    path = os.path.join(RELEASE_ASSETS, name)
    if not os.path.exists(path):
        return ["%s is not in %s, so the download page's size and checksum can't be checked" % (name, RELEASE_ASSETS)]
    with open(path, "rb") as f:
        data = f.read()
    problems = []
    if hashlib.sha256(data).hexdigest() != ZIP_SHA256:
        problems.append("ZIP_SHA256 is not the checksum of %s" % name)
    if "%.1f MB" % (len(data) / 1e6) != ZIP_SIZE:
        problems.append("ZIP_SIZE is not the size of %s" % name)
    return problems


def check_download():
    """The Download button's address must give the zip for VERSION: publish the release before the site."""
    try:
        with urllib.request.urlopen(urllib.request.Request(ZIP_URL, method="HEAD"), timeout=20) as answer:
            size = answer.headers.get("Content-Length")
    except urllib.error.HTTPError as error:
        return ["the Download button's address answers %d: %s. Publish the release on GitHub before the site" % (error.code, ZIP_URL)]
    except OSError as error:
        print("Not checked: the Download button's address, because GitHub can't be reached (%s). Build again before publishing." % error)
        return []
    path = os.path.join(RELEASE_ASSETS, os.path.basename(ZIP_URL))
    if os.path.exists(path) and size != str(os.path.getsize(path)):
        return ["the Download button's file is %s bytes, but %s is %d" % (size, path, os.path.getsize(path))]
    return []


def git(*arguments):
    """What a git command prints, or None if it fails."""
    result = subprocess.run(["git", "-C", ROOT, *arguments], capture_output=True, text=True)
    return result.stdout if result.returncode == 0 else None


def check_dates(pages):
    """A page whose text changed after its own date needs a new date, or search engines are told nothing changed."""
    if git("rev-parse", "HEAD") is None:
        print("Not checked: the pages' dates, because this folder has no git history.")
        return []
    problems = []
    for page in pages:
        date = modified(page)
        for shown in re.findall(r"Updated (\d{1,2} [A-Z][a-z]+ 20\d\d)", page["body"]):
            if datetime.datetime.strptime(shown, "%d %B %Y").date().isoformat() != own_date(page):
                problems.append('%s: shows "Updated %s", but its settings say %s' % (page["path"], shown, own_date(page)))
        if not date or date == datetime.date.today().isoformat():
            continue  # No date, or today's: a page published twice in one day can't have a newer one.
        # The page as it was on its date: the last commit up to that day, or the later one that set the date.
        source = "src/pages/" + page["file"]
        if date == own_date(page):
            dated = git("log", "-1", "--format=%ct %H", "-S", '"%s"' % date, "--", source)
        else:
            dated = git("log", "-1", "--format=%ct %H", "-S", 'RELEASE_DATE = "%s"' % date, "--", "src/build.py")
        if not dated:
            continue  # The date isn't committed yet, so it's new.
        by_day = git("log", "-1", "--format=%ct %H", "--until=%s 23:59:59" % date, "--", source)
        before = git("show", "%s:%s" % (max(filter(None, [dated, by_day])).split()[1], source))
        if before is None:
            continue
        old, new = words(before.split("-->", 1)[1]), words(page["body"])
        changed = sum(max(b - a, d - c) for kind, a, b, c, d in difflib.SequenceMatcher(None, old, new, autojunk=False).get_opcodes()
                      if kind != "equal")
        if changed >= DATED_CHANGE:
            problems.append("%s: %d words changed since its date, %s. Give it a new one" % (page["path"], changed, date))
    return problems


def words(body):
    """A page's words as written, without its markup and its own "Updated" date."""
    return re.sub(r"<[^>]+>", " ", re.sub(r"Updated \d{1,2} [A-Z][a-z]+ 20\d\d", "", body)).split()


def check(pages):
    problems, parsed, titles, descriptions = check_release() + check_download() + check_dates(pages), {}, {}, {}
    for old, target in REDIRECTS.items():
        if any(page["path"] == old for page in pages):
            problems.append("%s is both a page and a forwarded old address" % old)
    for page in pages:
        # A version filled in automatically would claim tests of a release nobody tested.
        for line in re.findall(r'<p class="tested">(.*?)</p>', page["body"]):
            if "{{version}}" in line and re.search(r"tested|played", line, re.I):
                problems.append('%s: a "tested" line must name the version really tested, not {{version}}' % page["path"])
            # The version changes with every release; a date typed next to it doesn't, and goes wrong.
            if "{{version}}" in line and re.search(r"\d{1,2} (January|February|March|April|May|June|July|August|September|October|November|December) 20\d\d", line):
                problems.append('%s: a "tested" line pairs {{version}} with a typed date; use {{release_date}} or name the version' % page["path"])
    for page in pages:
        parser = Page()
        parser.feed(open(page["output"], encoding="utf-8").read())
        parsed[page["path"]] = parser
    for path, p in parsed.items():
        where = path
        if p.h1 != 1:
            problems.append("%s: %d <h1> elements" % (where, p.h1))
        if not 25 <= len(p.title) <= 65:
            problems.append("%s: title is %d characters" % (where, len(p.title)))
        if not 70 <= len(p.description) <= 160:
            problems.append("%s: description is %d characters" % (where, len(p.description)))
        titles.setdefault(p.title, []).append(where)
        descriptions.setdefault(p.description, []).append(where)
        for img in p.images:
            if "alt" not in img or not img.get("width") or not img.get("height"):
                problems.append("%s: image %s lacks alt, width or height" % (where, img.get("src")))
            src = img.get("src", "")
            if src.startswith("/") and not os.path.exists(os.path.join(OUT, src.lstrip("/"))):
                problems.append("%s: image %s does not exist" % (where, src))
        for block in p.jsonld:
            try:
                json.loads(block)
            except ValueError as error:
                problems.append("%s: structured data does not parse (%s)" % (where, error))
        for href in p.links:
            if not href.startswith("/"):
                continue
            target, _, anchor = href.partition("#")
            if target in REDIRECTS:
                problems.append("%s: link to %s, which now forwards to %s" % (where, href, REDIRECTS[target]))
            elif target not in parsed and not os.path.exists(os.path.join(OUT, target.lstrip("/"))):
                problems.append("%s: link to %s, which does not exist" % (where, href))
            elif anchor and target in parsed and anchor not in parsed[target].ids:
                problems.append("%s: link to %s, but that page has no id %s" % (where, href, anchor))
    for old, target in REDIRECTS.items():
        page, _, anchor = target.partition("#")
        if page not in parsed or (anchor and anchor not in parsed[page].ids):
            problems.append("%s forwards to %s, which does not exist" % (old, target))
    for kind, seen in (("title", titles), ("description", descriptions)):
        for text, paths in seen.items():
            if len(paths) > 1:
                problems.append("same %s on %s" % (kind, ", ".join(paths)))
    return problems


if __name__ == "__main__":
    pages = build()
    problems = check(pages)
    for page in pages:
        print("built %-34s %s" % (page["path"], os.path.relpath(page["output"], ROOT)))
    if problems:
        print("\n%d problem(s):" % len(problems))
        for problem in problems:
            print("  " + problem)
        sys.exit(1)
    print("\nAll checks passed: %d pages, sitemap.xml, robots.txt." % len(pages))
