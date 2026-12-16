#!/usr/bin/env bash
# Set up the WordPress site: title, tagline, the home page, the theme, safe update settings and the geora-connector plugin.
# Run on the server, after the WordPress install page was finished by hand. Safe to run again: it updates the same home page.
#   deploy/site/setup.sh              set everything up
#   deploy/site/setup.sh --allow-search   let search engines index the site (do this when the site is ready)
set -euo pipefail
cd "$(dirname "$0")/../.."
DC=(deploy/dc.sh)
wp() { "${DC[@]}" run --rm -T wpcli "$@"; }
step() { echo; echo "==> $*"; }

wp core is-installed || { echo "WordPress is not installed yet. Finish the install page first." >&2; exit 1; }

if [ "${1:-}" = "--allow-search" ]; then
  wp option update blog_public 1
  echo "Search engines may index the site now."
  exit 0
fi

step "Title and tagline"
wp option update blogname "geora"
wp option update blogdescription "Your AI employee for SEO and GEO"
wp rewrite structure '/%postname%/' --hard

step "Theme"
wp theme is-installed twentytwentyfive || wp theme install twentytwentyfive
wp theme activate twentytwentyfive

step "Home page"
ID="$(wp post list --post_type=page --name=home --field=ID --posts_per_page=1 || true)"
if [ -z "$ID" ]; then
  ID="$(wp post create --post_type=page --post_status=publish --post_title="Home" --post_name=home --porcelain --post_content="$(cat deploy/site/homepage.html)")"
else
  wp post update "$ID" --post_content="$(cat deploy/site/homepage.html)"
fi
wp option update show_on_front page
wp option update page_on_front "$ID"
wp post delete "$(wp post list --post_type=page --name=sample-page --field=ID || true)" --force 2>/dev/null || true
wp post delete 1 --force 2>/dev/null || true

step "Safe updates and no unused plugins"
wp plugin delete hello akismet 2>/dev/null || true
wp config set WP_AUTO_UPDATE_CORE true --raw 2>/dev/null || true
wp plugin auto-updates enable --all 2>/dev/null || true
wp theme auto-updates enable --all 2>/dev/null || true
wp option update default_comment_status closed
wp option update default_ping_status closed

step "geora-connector plugin"
"${DC[@]}" cp wordpress-plugin/geora-connector wordpress:/var/www/html/wp-content/plugins/
"${DC[@]}" exec -T -u root wordpress chown -R www-data:www-data /var/www/html/wp-content/plugins/geora-connector
wp plugin activate geora-connector

echo; echo "Done. Home page id $ID. Search engines are $( [ "$(wp option get blog_public)" = 1 ] && echo allowed || echo blocked )."
