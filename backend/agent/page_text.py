"""
The words of a page that a person would call its content, for the texts we write for a customer's website: the page description and
the lines of llms.txt. Both use main_text, so there is one cleaning rule.

What is left out: skip links, navigation, the header and footer of the site, search and other forms, cookie banners, text that is only
for screen readers, and blocks that only repeat the name of the site or the title of the page.

This is not shared/_fetch_utils.py on purpose: the diagnosis measures pages with that extraction, so changing it would change scores.
"""

import re

from bs4 import BeautifulSoup, Comment

# A description that a theme or a site builder writes before the owner writes one.
PLACEHOLDER = re.compile(r"lorem ipsum|just another wordpress site|coming soon|under construction|default description|your description here", re.I)

# The words of a skip link in the languages we are likely to meet. The class and the target of the link are checked as well.
_SKIP_WORDS = re.compile(
    r"^\W*(skip\b|jump to\b|(go|zum|zur) (to )?(the )?(main )?(content|inhalt|hauptinhalt)|aller au (contenu|menu)|passer au contenu|"
    r"saltar (al|a la)\b|ir al contenido|pular para\b|ir para o conte|vai al contenuto|salta al contenuto|direkt zum\b|"
    r"(spring|ga) naar\b|przejd[zź] do|перейти к|跳到|跳至|跳过|跳過|コンテンツへ|本文へ|본문 바로가기)",
    re.I,
)
_SKIP_CLASS = re.compile(r"skip", re.I)
_SCREEN_READER_CLASSES = {"screen-reader-text", "sr-only", "visually-hidden", "visuallyhidden"}
_MENU_NAME = re.compile(r"(^|[-_])(nav|navbar|navigation|menu|breadcrumbs?)$", re.I)
# Only names that say "banner about cookies". A page about baking cookies keeps its text, and so does a wrapper that a consent
# plugin marks with its state (gdpr-enabled, cmplz-optin) or a section about the law itself.
_COOKIE_NAME = re.compile(
    r"(cookie|consent|gdpr)[-_]?(law[-_]?)?(banner|notice|bar|popup|modal|consent|msg|message|box|overlay|dialog|manager)|cookie[-_]?law|"
    r"onetrust[-_](consent|banner)|cybotcookiebot|cmplz[-_]cookiebanner|^cc-(window|banner)$",
    re.I,
)
# The line under the title of a post in a list: the date, the author, the categories and the comment count. It is the same on every
# post, so it says nothing about the page. Block themes, classic themes and common builders use these names.
_POST_META_NAME = re.compile(
    r"(^|[-_])(post[-_](date|terms|author|author[-_]name|comments[-_]link|meta|categories|tags)|entry[-_]meta|posted[-_]on|byline|"
    r"cat[-_]links|tags[-_]links|comments[-_]link|comments[-_]meta|taxonomy[-_]\w+|meta[-_]date|published|updated)$",
    re.I,
)
# What is left of a line like that when its words are gone: a separator on its own.
_ONLY_MARKS = re.compile(r"^[\s·•›»«‹|/\\–—-]*$")
_BLOCKS = ["address", "article", "aside", "blockquote", "br", "dd", "details", "div", "dl", "dt", "figcaption", "figure", "h1", "h2", "h3", "h4", "h5", "h6",
           "li", "main", "ol", "p", "pre", "section", "summary", "table", "td", "th", "tr", "ul"]
_NAME_ONLY_BLOCKS = ["div", "h1", "h2", "h3", "h4", "h5", "h6", "li", "p"]
_TITLE_MARKS = r"[|–—·»:-]"


def _norm(text: str) -> str:
    return " ".join((text or "").split())


def site_names(soup: BeautifulSoup, company_name: str = "") -> list[str]:
    """The names this site calls itself, longest first."""
    found = [company_name]
    tag = soup.find("meta", attrs={"property": "og:site_name"})
    if tag is not None:
        found.append(tag.get("content") or "")
    found += [element.get_text() for element in soup.select(".wp-block-site-title, .site-title")]
    return sorted({_norm(name) for name in found if _norm(name)}, key=lambda name: (-len(name), name))


def clean_title(title: str | None, names: list[str]) -> str:
    """A page title without the name of the site at its start or end. Empty when the title is nothing but the name."""
    text = _norm(title or "")
    for name in names:
        escaped = re.escape(name)
        # The mark needs a space before it at the end and after it at the start, so a name inside a word is not cut.
        text = re.sub(rf"\s+{_TITLE_MARKS}+\s*{escaped}$", "", text, flags=re.I)
        text = re.sub(rf"^{escaped}\s*{_TITLE_MARKS}+\s+", "", text, flags=re.I)
        if text.casefold() == name.casefold():
            return ""
    return text


def _is_skip_link(link, main_ids: set[str]) -> bool:
    """A link to a place on the same page that says, by its words, its class or its target, that it jumps over the menus."""
    href = (link.get("href") or "").strip()
    if not href.startswith("#"):
        return False
    text = _norm(link.get_text(" "))
    if _SKIP_WORDS.search(text) or any(_SKIP_CLASS.search(name) for name in link.get("class") or []):
        return True
    # In any language: a short link outside the main part of the page that jumps straight to it.
    return href[1:] in main_ids and len(text) <= 60 and link.find_parent("main") is None


def _mostly_links(element) -> bool:
    """A menu is made of links. A wrapper with a class like has-nav is made of text."""
    text = len(_norm(element.get_text(" ")))
    return 2 * sum(len(_norm(a.get_text(" "))) for a in element.find_all("a")) >= text


def _is_boilerplate(element) -> bool:
    if element.name in ("nav", "select", "textarea", "label", "dialog"):
        return True
    if element.name == "button":  # the question of a list that opens and closes is often a button
        return not _norm(element.get_text(" ")).endswith(("?", "？"))
    if element.name == "form":  # some site builders put the whole page in one form
        return element.find(["p", "li", "h1", "h2", "h3", "h4", "article", "main"]) is None
    if element.name in ("header", "footer"):
        return element.find_parent(["article", "main"]) is None  # the header of an article holds its title and stays
    if element.get("role") in ("navigation", "banner", "contentinfo", "search", "dialog", "alertdialog"):
        return True
    classes = element.get("class") or []
    if _SCREEN_READER_CLASSES.intersection(classes):
        return True
    names = [*classes, element.get("id") or ""]
    if any(_COOKIE_NAME.search(name) for name in names):
        return True
    if element.name == "time" or any(_POST_META_NAME.search(name) for name in names):
        return True
    return element.name in ("div", "ul", "ol", "section", "aside") and any(_MENU_NAME.search(name) for name in names) and _mostly_links(element)


def _holds_the_content(element) -> bool:
    """True when removing this element would remove the page itself (a theme that puts a class like has-menu around everything)."""
    return element.name in ("html", "body", "main") or element.find(["main", "h1", "article"]) is not None


def main_text(html: str, company_name: str = "") -> str:
    """The content of a page as one line of text. Empty when nothing is left."""
    soup = BeautifulSoup(html or "", "html.parser")
    names = site_names(soup, company_name)
    title = clean_title(soup.title.get_text() if soup.title else "", names)
    for tag in soup(["title", "script", "style", "noscript", "svg", "template", "iframe"]):
        tag.decompose()
    for comment in soup.find_all(string=lambda value: isinstance(value, Comment)):
        comment.extract()
    # Looked up once: a page with thousands of links to itself must not be searched once for each of them.
    main_ids = {e.get("id") for e in [*soup.find_all("main"), *soup.find_all(attrs={"role": "main"})] if e.get("id")}
    for link in [a for a in soup.find_all("a", href=True) if _is_skip_link(a, main_ids)]:
        link.decompose()
    for element in soup.find_all(True):
        if not element.decomposed and _is_boilerplate(element) and not _holds_the_content(element):
            element.decompose()

    repeated = {name.casefold() for name in names}
    headings = repeated | ({title.casefold()} if title else set())
    for element in soup.find_all(_NAME_ONLY_BLOCKS):
        if element.decomposed:
            continue
        if _norm(element.get_text(" ")).casefold() in (headings if element.name == "h1" else repeated):
            element.decompose()
    # A separator that stood between two of those lines (a dot, an arrow) has nothing left to separate.
    for element in soup.find_all(["p", "span", "div", "li"]):
        if not element.decomposed and not element.find(["img", "a"]) and _ONLY_MARKS.match(element.get_text()):
            element.decompose()
    for tag in soup.find_all(_BLOCKS):
        tag.insert_before(" ")
        tag.insert_after(" ")

    root = soup.find("main") or soup.find(attrs={"role": "main"})
    text = _norm(root.get_text()) if root is not None else ""
    # Broken markup can leave the content outside the body, so an empty body is not the end of it.
    body = _norm(soup.body.get_text()) if soup.body is not None else ""
    return text or body or _norm(soup.get_text())
