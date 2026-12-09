<?php
/**
 * Runs when the plugin is deleted. It removes everything the plugin saved.
 */

if ( ! defined( 'WP_UNINSTALL_PLUGIN' ) ) {
	exit;
}

delete_option( 'geora_llms_txt' );
delete_option( 'geora_home_jsonld' );
delete_option( 'geora_home_description' );
delete_post_meta_by_key( '_geora_jsonld' );
delete_post_meta_by_key( '_geora_meta_description' );
