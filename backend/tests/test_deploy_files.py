"""
The deploy files (deploy/): what can be checked without Docker. The CI job "deploy files" builds the images, validates the Caddyfile
and starts the api with an empty production setup. These tests keep the promises that matter for security from being edited away.
"""

import json
import os
import re
import shutil
import subprocess
import unittest
from pathlib import Path

from shared import config

ROOT = Path(__file__).resolve().parents[2]
DEPLOY = ROOT / "deploy"
SECRET_NAMES = ("PASSWORD", "SECRET", "KEY", "SALT", "TOKEN")
# Names with "KEY" in them that are not secrets.
NOT_SECRET = {"TURNSTILE_SITE_KEY", "BACKUP_AGE_PUBLIC_KEY", "GOOGLE_OAUTH_CLIENT_ID"}


def env_lines(text: str) -> dict[str, str]:
    return {m.group(1): m.group(2) for m in re.finditer(r"^([A-Z][A-Z0-9_]*)=(.*)$", text, re.M)}


class EnvExampleTests(unittest.TestCase):
    text = (DEPLOY / ".env.production.example").read_text()

    def test_no_secret_has_a_value(self):
        for name, value in env_lines(self.text).items():
            if any(word in name for word in SECRET_NAMES) and name not in NOT_SECRET:
                self.assertEqual(value, "", f"{name} must be empty in the example")

    def test_every_setting_the_production_check_wants_is_named(self):
        asked = ("DATABASE_URL", "SECRETS_KEY", "GOOGLE_OAUTH_CLIENT_ID", "GOOGLE_OAUTH_CLIENT_SECRET", "OAUTH_REDIRECT_URL", "OWNER_EMAILS", "CONTACT_URL",
                 "ENABLED_WORK_LINES", "TRUST_FORWARDED_FOR", "PERPLEXITY_API_KEY", "DEEPSEEK_API_KEY", "TURNSTILE_SITE_KEY", "TURNSTILE_SECRET_KEY", "IP_HASH_SALT")
        names = set(env_lines(self.text))
        # DATABASE_URL is made by the compose file from POSTGRES_PASSWORD.
        for name in set(asked) - {"DATABASE_URL"}:
            self.assertIn(name, names)
        self.assertIn("POSTGRES_PASSWORD", names)
        problems = " ".join(config.production_problems(config.Settings(perplexity_api_key=None, deepseek_api_key=None), {}))
        # The Turnstile pair and the salt have their own check (_check_abuse_settings).
        for name in set(asked) - {"TURNSTILE_SITE_KEY", "TURNSTILE_SECRET_KEY", "IP_HASH_SALT"}:
            self.assertIn(name, problems)

    def test_the_real_file_is_never_committed(self):
        self.assertIn("deploy/.env.production", (ROOT / ".gitignore").read_text().splitlines())
        tracked = subprocess.run(["git", "ls-files", "deploy"], cwd=ROOT, capture_output=True, text=True).stdout.split()
        self.assertNotIn("deploy/.env.production", tracked)

    def test_the_admin_token_is_not_asked_for_in_production(self):
        self.assertNotIn("ADMIN_TOKEN=", self.text)


class CaddyfileTests(unittest.TestCase):
    text = (DEPLOY / "Caddyfile").read_text()

    def test_the_team_routes_are_guarded_by_the_address_of_the_connection(self):
        self.assertIn("@outside not remote_ip {$ADMIN_DOOR_RANGES:172.30.0.1/32}", self.text)
        self.assertNotIn("private_ranges", self.text)  # not "any private address": only the gateway of the edge network
        for name in ("@team_api", "@team_pages"):
            block = self.text[self.text.index(f"handle {name}"):]
            self.assertIn('respond @outside "Not found" 404', block.split("}")[0], name)
        for path in ("/api/admin/*", "/api/health/queue", "/admin/*", "/api/technical-package", "/api/answer-capsules"):
            self.assertIn(path, self.text)

    def test_the_open_routes_are_a_list_and_do_not_include_the_team_routes(self):
        line = next(l for l in self.text.splitlines() if l.strip().startswith("@api_open"))
        self.assertNotIn("/api/admin", line)
        self.assertNotIn("/api/*", line)
        for path in ("/api/diagnoses", "/api/reports/*", "/api/auth/*", "/api/me", "/api/workspaces/*", "/api/capture-lead"):
            self.assertIn(path, line)

    def test_the_visitor_address_comes_only_from_cloudflare_and_the_api_gets_one_clean_value(self):
        self.assertIn("import /etc/caddy/cloudflare_ips.caddy", self.text)
        self.assertIn("header_up X-Forwarded-For {client_ip}", self.text)
        self.assertIn("request_header -X-Admin-Token", self.text)
        ranges = (DEPLOY / "cloudflare_ips.caddy").read_text()
        self.assertIn("trusted_proxies static", ranges)
        self.assertNotIn("0.0.0.0/0", ranges)

    def test_nothing_listens_on_the_host_except_the_web_ports(self):
        compose = (DEPLOY / "docker-compose.prod.yml").read_text()
        ports = re.findall(r'^\s+- "([^"]+:\d+(?:/udp)?)"\s*$', compose, re.M)
        self.assertEqual(sorted(ports), ["0.0.0.0:443:443", "0.0.0.0:443:443/udp", "0.0.0.0:80:80"])


def _compose_config():
    """The compose file as docker resolves it, or None when docker is not here (the CI job and a Mac with Docker both have it)."""
    if shutil.which("docker") is None:
        return None
    env = {**os.environ, "POSTGRES_PASSWORD": "x", "WORDPRESS_DB_PASSWORD": "x", "MARIADB_ROOT_PASSWORD": "x", "SITE_DOMAIN": "a.example",
           "APP_DOMAIN": "app.a.example", "VERTEX_SA_FILE": str(DEPLOY / "Caddyfile")}
    result = subprocess.run(["docker", "compose", "--profile", "tools", "-f", str(DEPLOY / "docker-compose.prod.yml"), "config", "--format", "json"],
                            capture_output=True, text=True, env=env, cwd=ROOT)
    if result.returncode != 0:
        return None
    return json.loads(result.stdout)


GEORA_SECRETS = {"SECRETS_KEY", "GOOGLE_OAUTH_CLIENT_SECRET", "TURNSTILE_SECRET_KEY", "IP_HASH_SALT", "PERPLEXITY_API_KEY", "DEEPSEEK_API_KEY",
                 "ANTHROPIC_API_KEY", "DATABASE_URL", "GOOGLE_APPLICATION_CREDENTIALS"}
BACKUP_SECRETS = {"RCLONE_CONFIG_R2_SECRET_ACCESS_KEY", "RCLONE_CONFIG_R2_ACCESS_KEY_ID", "BACKUP_AGE_PUBLIC_KEY", "MYSQL_PWD"}
SA_TARGET = "/run/secrets/vertex-sa.json"


class ComposeStructureTests(unittest.TestCase):
    """The networks and the settings of each container, as docker reads the file."""

    @classmethod
    def setUpClass(cls):
        cls.config = _compose_config()
        if cls.config is None:
            raise unittest.SkipTest("docker compose is not available")
        cls.services = cls.config["services"]

    def nets(self, name):
        return set(self.services[name]["networks"])

    def test_only_caddy_is_on_the_edge_network_and_its_address_range_is_fixed(self):
        self.assertEqual([n for n in self.services if "edge" in self.nets(n)], ["caddy"])
        self.assertEqual(self.config["networks"]["edge"]["ipam"]["config"], [{"subnet": "172.30.0.0/24", "gateway": "172.30.0.1"}])
        self.assertEqual(self.services["caddy"]["networks"]["edge"]["gw_priority"], 1000)
        self.assertEqual(self.services["caddy"]["environment"]["ADMIN_DOOR_RANGES"], "172.30.0.1/32")

    def test_wordpress_and_its_database_cannot_reach_the_product(self):
        for name in ("wordpress", "mariadb"):
            self.assertEqual(self.nets(name), {"wp"}, name)
        for name in ("api", "worker", "postgres", "migrate"):
            self.assertEqual(self.nets(name), {"app"}, name)
        self.assertEqual(self.nets("caddy"), {"edge", "app", "wp"})
        self.assertEqual(self.nets("backup"), {"app", "wp"})

    def test_only_caddy_publishes_ports(self):
        self.assertEqual([n for n, svc in self.services.items() if svc.get("ports")], ["caddy"])

    def test_the_settings_of_each_container(self):
        env = {name: set(svc.get("environment", {})) for name, svc in self.services.items()}
        for name in ("wordpress", "mariadb", "postgres", "caddy"):
            self.assertFalse((GEORA_SECRETS | BACKUP_SECRETS) & env[name], name)
        self.assertEqual(env["caddy"], {"SITE_DOMAIN", "APP_DOMAIN", "CADDY_GLOBAL", "ADMIN_DOOR_RANGES"})
        for name in ("api", "worker", "migrate"):
            self.assertFalse(BACKUP_SECRETS & env[name], name)
            self.assertFalse({"WORDPRESS_DB_PASSWORD", "MARIADB_ROOT_PASSWORD", "POSTGRES_PASSWORD"} & env[name], name)
        self.assertFalse(GEORA_SECRETS & env["backup"])
        self.assertFalse(any(svc.get("env_file") for svc in self.services.values()), "no container is given the whole settings file")

    def test_the_service_account_file_is_read_only_and_only_for_the_api_and_the_worker(self):
        for name, svc in self.services.items():
            targets = {v["target"]: v for v in svc.get("volumes", [])}
            if name in ("api", "worker", "migrate"):
                self.assertTrue(targets[SA_TARGET]["read_only"], name)
            else:
                self.assertNotIn(SA_TARGET, targets, name)


class ScriptTests(unittest.TestCase):
    def test_every_script_is_valid_bash_and_stops_at_a_problem(self):
        for path in [DEPLOY / "deploy.sh", DEPLOY / "site" / "setup.sh", DEPLOY / "update-cloudflare-ips.sh", *(DEPLOY / "backup").glob("*.sh")]:
            self.assertEqual(subprocess.run(["bash", "-n", str(path)], capture_output=True).returncode, 0, path.name)
            # backup.sh has no -e on purpose: it checks each step itself so that it can write the failure down before it stops.
            self.assertRegex(path.read_text(), r"(?m)^set -[euo]+", path.name)

    def test_the_backup_is_encrypted_with_a_public_key_and_has_no_key_in_it(self):
        text = (DEPLOY / "backup" / "backup.sh").read_text()
        self.assertIn('age -r "$BACKUP_AGE_PUBLIC_KEY"', text)
        self.assertNotIn("AGE-SECRET-KEY", text)
        self.assertNotIn("age -d", text)

    def test_a_failed_backup_is_written_down_and_the_exit_is_not_zero(self):
        text = (DEPLOY / "backup" / "backup.sh").read_text()
        self.assertIn("record fail", text)
        self.assertRegex(text, r"fail\(\) \{[^}]*exit 1")

    def test_the_deploy_script_backs_up_before_it_migrates_and_never_migrates_on_start(self):
        text = (DEPLOY / "deploy.sh").read_text()
        self.assertLess(text.index("backup.sh"), text.index("run --rm migrate"))
        compose = (DEPLOY / "docker-compose.prod.yml").read_text()
        for service in ("api", "worker"):
            block = compose[compose.index(f"\n  {service}:"):].split("\n\n")[0]
            self.assertNotIn("alembic", block)

    def test_wordpress_starts_before_the_first_backup_reads_its_files(self):
        text = (DEPLOY / "deploy.sh").read_text()
        self.assertLess(text.index("up -d wordpress"), text.index("backup.sh"))

    def test_init_env_asks_for_every_secret_that_production_needs_from_outside(self):
        text = (DEPLOY / "init-env.sh").read_text()
        for name in ("DEEPSEEK_API_KEY", "GOOGLE_OAUTH_CLIENT_SECRET", "TURNSTILE_SECRET_KEY"):
            self.assertIn("V_" + name, text, name)

    def test_the_home_page_points_to_the_app_and_the_mailbox_and_makes_no_promise(self):
        text = (DEPLOY / "site" / "homepage.html").read_text()
        self.assertIn('href="https://app.getgeora.com"', text)
        self.assertIn('href="mailto:hello@getgeora.com"', text)
        self.assertNotIn("guarantee you", text.lower())

    def test_the_site_setup_script_can_be_run_again(self):
        text = (DEPLOY / "site" / "setup.sh").read_text()
        self.assertIn("wp post update", text)  # an existing home page is updated, not made twice

    def test_the_images_run_as_a_user_that_is_not_root(self):
        self.assertIn("USER geora", (DEPLOY / "Dockerfile").read_text())
        self.assertIn("USER backup", (DEPLOY / "backup" / "Dockerfile").read_text())


if __name__ == "__main__":
    unittest.main()
