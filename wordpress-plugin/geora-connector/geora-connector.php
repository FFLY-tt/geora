<?php
/**
 * Plugin Name: geora connector
 * Description: Lets geora put approved structured data, page descriptions and an llms.txt file on this site. Nothing changes until you approve it in geora.
 * Version: 1.1.0
 * Requires at least: 5.6
 * Requires PHP: 7.4
 * License: GPL-2.0-or-later
 * Text Domain: geora-connector
 */

if ( ! defined( 'ABSPATH' ) ) {
	exit;
}

require_once __DIR__ . '/includes/functions.php';

const GEORA_META_JSONLD      = '_geora_jsonld';
const GEORA_META_DESCRIPTION = '_geora_meta_description';
const GEORA_OPTION_LLMS      = 'geora_llms_txt';
const GEORA_OPTION_HOME      = 'geora_home_jsonld';
const GEORA_OPTION_HOME_DESC = 'geora_home_description';

/** True when a plugin that already prints the page description is active. We then write its field and print nothing ourselves. */
function geora_seo_plugin() {
	if ( defined( 'WPSEO_VERSION' ) ) {
		return 'yoast';
	}
	if ( defined( 'RANK_MATH_VERSION' ) ) {
		return 'rank_math';
	}
	return '';
}

/** The page meta. Only a person who may edit the post can write it through the REST api, and the value is checked before it is saved. */
function geora_register_meta() {
	foreach ( array( 'post', 'page' ) as $type ) {
		register_post_meta(
			$type,
			GEORA_META_JSONLD,
			array(
				'type'              => 'string',
				'single'            => true,
				'show_in_rest'      => true,
				'sanitize_callback' => 'geora_sanitize_stored_jsonld',
				'auth_callback'     => function ( $allowed, $meta_key, $post_id ) {
					return current_user_can( 'edit_post', $post_id );
				},
			)
		);
	}
}
add_action( 'init', 'geora_register_meta' );

/** A stored value is kept only when it is a map of valid JSON-LD objects. Anything else is dropped. */
function geora_sanitize_stored_jsonld( $value ) {
	$texts = geora_jsonld_texts( $value );
	return empty( $texts ) ? '' : $value;
}

/** What to print in the head of a page. */
function geora_head() {
	$stored = '';
	$desc   = '';
	if ( is_singular() ) {
		$id     = get_queried_object_id();
		$stored = (string) get_post_meta( $id, GEORA_META_JSONLD, true );
		$desc   = '' === geora_seo_plugin() ? (string) get_post_meta( $id, GEORA_META_DESCRIPTION, true ) : '';
	} elseif ( is_front_page() ) {
		$stored = (string) get_option( GEORA_OPTION_HOME, '' );
		$desc   = '' === geora_seo_plugin() ? (string) get_option( GEORA_OPTION_HOME_DESC, '' ) : '';
	}
	echo geora_jsonld_tags( $stored ); // phpcs:ignore WordPress.Security.EscapeOutput -- every text is checked and escaped in geora_clean_jsonld.
	echo geora_meta_tag( $desc ); // phpcs:ignore WordPress.Security.EscapeOutput -- escaped in geora_meta_tag.
}
add_action( 'wp_head', 'geora_head', 5 );

/** Answer /llms.txt from the saved text. A real file on the server wins, because the server answers before WordPress runs. */
function geora_serve_llms() {
	$uri  = isset( $_SERVER['REQUEST_URI'] ) ? wp_unslash( $_SERVER['REQUEST_URI'] ) : ''; // phpcs:ignore
	$home = (string) wp_parse_url( home_url(), PHP_URL_PATH );
	if ( ! geora_is_llms_path( $uri, $home ) ) {
		return;
	}
	$text = (string) get_option( GEORA_OPTION_LLMS, '' );
	if ( '' === $text ) {
		return;
	}
	status_header( 200 );
	header( 'Content-Type: text/plain; charset=utf-8' );
	header( 'X-Robots-Tag: noindex' );
	echo $text; // phpcs:ignore WordPress.Security.EscapeOutput -- plain text, sent as text/plain.
	exit;
}
add_action( 'parse_request', 'geora_serve_llms', 1 );

/** The post a url points to: array( 'post_id' => n ) or array( 'home' => true ), or null. The url must be on this site. */
function geora_resolve( $url ) {
	$url = (string) $url;
	if ( 0 !== strpos( $url, home_url() ) && 0 !== strpos( $url, site_url() ) ) {
		return null;
	}
	$id = url_to_postid( $url );
	if ( $id ) {
		return array( 'post_id' => (int) $id );
	}
	$path = trim( (string) wp_parse_url( $url, PHP_URL_PATH ), '/' );
	$home = trim( (string) wp_parse_url( home_url(), PHP_URL_PATH ), '/' );
	return $path === $home ? array( 'home' => true ) : null;
}

function geora_rest_routes() {
	$admin = function () {
		return current_user_can( 'manage_options' );
	};
	register_rest_route(
		'geora/v1',
		'/status',
		array(
			'methods'             => 'GET',
			// An editor may ask, because changing a page needs no more than that. Each change checks its own right.
			'permission_callback' => function () {
				return current_user_can( 'edit_posts' );
			},
			'callback'            => function () {
				return array(
					'plugin'     => 'geora-connector',
					'version'    => GEORA_CONNECTOR_VERSION,
					'seo_plugin' => geora_seo_plugin(),
					'llms_file'  => file_exists( ABSPATH . 'llms.txt' ),
					// Empty means plain links. geora then asks the owner to check the llms.txt file by hand.
					'permalink_structure' => (string) get_option( 'permalink_structure' ),
				);
			},
		)
	);
	register_rest_route(
		'geora/v1',
		'/jsonld',
		array(
			'methods'             => 'POST',
			'permission_callback' => function ( $request ) {
				$target = geora_resolve( $request['url'] );
				if ( null === $target ) {
					return current_user_can( 'manage_options' );
				}
				return isset( $target['post_id'] ) ? current_user_can( 'edit_post', $target['post_id'] ) : current_user_can( 'manage_options' );
			},
			'callback'            => function ( $request ) {
				$target = geora_resolve( $request['url'] );
				if ( null === $target ) {
					return new WP_Error( 'geora_no_page', 'This address is not a page of this site.', array( 'status' => 404 ) );
				}
				$old = isset( $target['post_id'] ) ? get_post_meta( $target['post_id'], GEORA_META_JSONLD, true ) : get_option( GEORA_OPTION_HOME, '' );
				$new = geora_merge_jsonld( $old, $request['key'], $request['data'] );
				if ( null === $new ) {
					return new WP_Error( 'geora_bad_data', 'The structured data is not valid.', array( 'status' => 422 ) );
				}
				if ( isset( $target['post_id'] ) ) {
					update_post_meta( $target['post_id'], GEORA_META_JSONLD, wp_slash( $new ) );
				} else {
					update_option( GEORA_OPTION_HOME, $new, false );
				}
				return array( 'saved' => true );
			},
		)
	);
	register_rest_route(
		'geora/v1',
		'/meta-description',
		array(
			'methods'             => 'POST',
			'permission_callback' => function ( $request ) {
				$target = geora_resolve( $request['url'] );
				return null !== $target && isset( $target['post_id'] ) ? current_user_can( 'edit_post', $target['post_id'] ) : current_user_can( 'manage_options' );
			},
			'callback'            => function ( $request ) {
				$target = geora_resolve( $request['url'] );
				$text   = geora_clean_description( $request['description'] );
				if ( null === $target || null === $text ) {
					return new WP_Error( 'geora_bad_data', 'The description or the address is not valid.', array( 'status' => 422 ) );
				}
				$seo = geora_seo_plugin();
				if ( isset( $target['post_id'] ) ) {
					$field = 'yoast' === $seo ? '_yoast_wpseo_metadesc' : ( 'rank_math' === $seo ? 'rank_math_description' : GEORA_META_DESCRIPTION );
					update_post_meta( $target['post_id'], $field, wp_slash( $text ) );
				} elseif ( '' === $seo ) {
					update_option( GEORA_OPTION_HOME_DESC, $text, false );
				} else {
					return new WP_Error( 'geora_home_seo', 'Set the description of the home page in your SEO plugin.', array( 'status' => 409 ) );
				}
				return array( 'saved' => true, 'written_to' => '' === $seo ? 'geora' : $seo );
			},
		)
	);
	register_rest_route(
		'geora/v1',
		'/llms',
		array(
			'methods'             => 'POST',
			'permission_callback' => $admin,
			'callback'            => function ( $request ) {
				if ( null === geora_resolve( $request['url'] ) ) {
					return new WP_Error( 'geora_no_page', 'This address is not a page of this site.', array( 'status' => 404 ) );
				}
				if ( file_exists( ABSPATH . 'llms.txt' ) ) {
					return new WP_Error( 'geora_llms_file', 'A real llms.txt file exists on this site and is not replaced.', array( 'status' => 409 ) );
				}
				$text = geora_clean_llms( $request['content'] );
				if ( null === $text ) {
					return new WP_Error( 'geora_bad_data', 'The text is not valid.', array( 'status' => 422 ) );
				}
				update_option( GEORA_OPTION_LLMS, $text, false );
				return array( 'saved' => true );
			},
		)
	);
}
add_action( 'rest_api_init', 'geora_rest_routes' );
