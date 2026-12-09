# geora connector

A very small WordPress plugin. It lets geora put on your site only what you approved: structured data for a page, a page description, and an llms.txt file. It changes nothing by itself.

## Install in three steps
1. In geora, open the settings section of your workspace page and download the plugin file.
2. In WordPress, go to Plugins, then Add New Plugin, then Upload Plugin. Choose the file and press Install Now.
3. Press Activate. Then tell us. We check that it works before we change anything.

## What it does
- Adds a hidden field to each post and page. geora fills it with structured data you approved. The plugin checks that it is valid JSON, and prints it in the head of the page.
- Prints the page description you approved. If Yoast SEO or Rank Math is active, the plugin does not print anything itself. geora writes the description into their field, so there is no double tag.
- Answers /llms.txt from the text you approved. A real llms.txt file on your server is never replaced. With plain permalinks your server may not pass /llms.txt to WordPress, so geora asks you to change the setting or add the file yourself.
- Does not change robots.txt. We only suggest changes to it.

## Who can change what
The plugin uses the normal WordPress rules. Only a user who can edit a post can change it. The home page without a fixed page, and the llms.txt file, need an administrator. We suggest you give us an administrator. geora uses an application password of a user you choose.

## Remove it
Deactivate and delete the plugin in WordPress. It removes everything it saved.

## Developers
`php tests/run.php` runs the tests of the plain functions. No WordPress is needed.
