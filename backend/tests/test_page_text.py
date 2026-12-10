"""
The one cleaning of page text for llms.txt and page descriptions (agent/page_text.py). The fixtures wp_home.html and wp_pricing.html
are pages of the local WordPress of scripts/wp-dev.sh, with styles and scripts removed: the pages whose "Skip to content" and repeated
site name reached a live description in the end to end run.
"""

import time
import unittest
from pathlib import Path

from agent import page_text

FIXTURES = Path(__file__).resolve().parent / "fixtures"
SENTENCE = "Acme Demo helps small teams plan their work, share it and finish it on time without long meetings."


def real(name: str) -> str:
    return page_text.main_text((FIXTURES / f"wp_{name}.html").read_text(), "Acme Demo")


def clean(body: str, head: str = "") -> str:
    return page_text.main_text(f"<!doctype html><html><head><title>Pricing | Acme</title>{head}</head><body>{body}</body></html>", "Acme")


class RealWordPressPageTests(unittest.TestCase):
    def test_the_home_page_starts_with_its_content(self):
        text = real("home")
        self.assertEqual(text, "Hello world! Welcome to WordPress. This is your first post. Edit or delete it, then start writing!")
        for boilerplate in ("Skip to content", "Acme Demo", "Posts", "Sample Page", "Pricing", "Designed with", "LinkedIn", "Search",
                            "December", "Uncategorized", "comment", "Join the conversation", "·", "›"):
            self.assertNotIn(boilerplate, text)

    def test_a_page_keeps_every_sentence_and_loses_the_site_name_the_title_and_the_menus(self):
        self.assertEqual(real("pricing"), " ".join([SENTENCE] * 3))


class PostListTests(unittest.TestCase):
    def test_the_date_the_categories_and_the_comment_line_of_a_post_are_removed(self):
        body = (
            '<main><article><h2>Plans for spring</h2><div class="entry-meta"><span class="posted-on"><time>May 1, 2026</time></span>'
            '<span class="byline">by Ana</span></div><p>We open two new offices.</p>'
            '<span class="cat-links"><a href="/c">News</a></span><p>No comments · Be the first to comment ›</p></article></main>'
        )
        # The last line is plain text without a class, so it stays: only the marked lines are removed.
        self.assertEqual(clean(body), "Plans for spring We open two new offices. No comments · Be the first to comment ›")

    def test_a_separator_with_nothing_beside_it_is_removed_but_a_link_made_of_marks_stays(self):
        self.assertEqual(clean('<main><p>One.</p><p>·</p><p><span>›</span></p><p>Two.</p></main>'), "One. Two.")
        self.assertEqual(clean('<main><p>One.</p><p><a href="/next">›</a></p></main>'), "One. ›")

    def test_a_page_that_is_the_content_is_not_removed_by_a_meta_class(self):
        self.assertEqual(clean('<div class="post-meta"><main><p>Body.</p></main></div>'), "Body.")


class SkipLinkTests(unittest.TestCase):
    def test_skip_links_of_many_languages_are_removed(self):
        for words in ("Skip to content", "Skip to main", "Aller au contenu", "Saltar al contenido", "Zum Inhalt springen", "Vai al contenuto",
                      "Pular para o conteúdo", "跳到内容", "コンテンツへスキップ"):
            self.assertEqual(clean(f'<a href="#x">{words}</a><p>Body.</p>'), "Body.", words)

    def test_the_class_or_the_target_is_enough_in_any_language(self):
        self.assertEqual(clean('<a class="skip-link" href="#x">Hopp</a><p>Body.</p>'), "Body.")
        self.assertEqual(clean('<div><a href="#top">Hoppa vidare</a></div><div id="top" role="main"><p>Body.</p></div>'), "Body.")

    def test_other_links_inside_the_page_stay(self):
        self.assertEqual(clean('<main id="m"><p>Read <a href="#plans">our plans</a> and <a href="#m">go back up</a>.</p></main>'), "Read our plans and go back up.")
        self.assertEqual(clean('<p><a href="/skip">Skip the queue</a> with us.</p>'), "Skip the queue with us.")


class BoilerplateTests(unittest.TestCase):
    def test_menus_footers_cookie_banners_and_forms_are_removed(self):
        body = (
            '<header><a href="/">Acme</a></header><div class="main-menu"><a href="/a">Docs</a></div><div role="navigation">Home</div>'
            '<div id="cookie-banner">We use cookies. Accept all.</div><div class="cmplz-cookiebanner">Manage consent</div><div id="onetrust-consent-sdk">Accept</div>'
            '<main><p>Body.</p><form><label>Email</label><button>Send</button></form></main><footer>All rights reserved</footer>'
        )
        self.assertEqual(clean(body), "Body.")

    def test_a_page_about_cookies_keeps_its_words(self):
        self.assertEqual(clean('<div class="cookie-recipe"><p>We bake cookies.</p></div>'), "We bake cookies.")

    def test_a_wrapper_with_a_menu_like_name_around_the_whole_page_stays(self):
        self.assertEqual(clean('<div class="has-menu"><main><h1>Plans</h1><p>Body.</p></main></div>'), "Plans Body.")
        self.assertEqual(clean('<form id="aspnet"><h1>Plans</h1><p>Body.</p></form>'), "Plans Body.")

    def test_wrappers_and_sections_without_a_main_heading_keep_their_text(self):
        words = "We plan work for small teams."
        for wrapper in ('<form id="aspnetForm"><h2>Plans</h2><p>{}</p></form>', '<div class="site-wrapper has-nav"><p>{}</p></div>',
                        '<div class="page-with-side-menu">{} <a href="/a">More</a></div>', '<div class="gdpr-enabled"><p>{}</p></div>',
                        '<div id="wrapper" class="cmplz-optin"><p>{}</p></div>', '<section id="gdpr"><p>{}</p></section>',
                        '<div class="gdpr-compliance-content">{}</div>'):
            self.assertIn(words, clean(wrapper.format(words)), wrapper)

    def test_a_question_on_a_button_stays_and_other_buttons_go(self):
        self.assertEqual(clean("<button>Can I cancel?</button><div>Yes.</div><button>Buy now</button>"), "Can I cancel? Yes.")

    def test_a_search_form_goes(self):
        self.assertEqual(clean('<form><label>Search</label><input><button>Go</button></form><p>Body.</p>'), "Body.")

    def test_thousands_of_links_to_the_same_page_are_quick(self):
        started = time.monotonic()
        clean('<a href="#z">link</a>' * 8000)
        self.assertLess(time.monotonic() - started, 20)

    def test_the_header_of_an_article_keeps_its_title(self):
        self.assertEqual(clean("<article><header><h2>A story</h2></header><p>Body.</p></article>"), "A story Body.")

    def test_the_name_alone_is_removed_but_a_sentence_that_has_it_stays(self):
        self.assertEqual(clean("<p>Acme</p><h1>Pricing</h1><div><p>acme</p></div><p><strong>Acme</strong> helps teams.</p>"), "Acme helps teams.")

    def test_nothing_left_is_an_empty_text_and_broken_html_does_not_raise(self):
        self.assertEqual(page_text.main_text("<nav>Home</nav>"), "")
        self.assertEqual(page_text.main_text(""), "")
        self.assertEqual(page_text.main_text("<div><p>Open"), "Open")


class TitleTests(unittest.TestCase):
    def test_the_site_name_is_cut_from_either_end(self):
        names = ["Acme Demo"]
        for title in ("Pricing – Acme Demo", "Pricing | Acme Demo", "Pricing - Acme Demo", "Acme Demo: Pricing", "Pricing"):
            self.assertEqual(page_text.clean_title(title, names), "Pricing", title)
        self.assertEqual(page_text.clean_title("Acme Demo", names), "")
        self.assertEqual(page_text.clean_title("Plans for Acme Demo teams", names), "Plans for Acme Demo teams")
        self.assertEqual(page_text.clean_title("Non-Acme Demo", names), "Non-Acme Demo")


if __name__ == "__main__":
    unittest.main()
