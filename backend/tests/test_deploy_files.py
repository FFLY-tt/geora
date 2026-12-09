"""
The deploy files (deploy/): what can be checked without Docker. The CI job "deploy files" builds the images, validates the Caddyfile
and starts the api with an empty production setup. These tests keep the promises that matter for security from being edited away.
"""

import re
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
        self.assertIn("@outside not remote_ip {$ADMIN_DOOR_RANGES:private_ranges}", self.text)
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


class ScriptTests(unittest.TestCase):
    def test_every_script_is_valid_bash_and_stops_at_a_problem(self):
        for path in [DEPLOY / "deploy.sh", DEPLOY / "update-cloudflare-ips.sh", *(DEPLOY / "backup").glob("*.sh")]:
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

    def test_the_images_run_as_a_user_that_is_not_root(self):
        self.assertIn("USER geora", (DEPLOY / "Dockerfile").read_text())
        self.assertIn("USER backup", (DEPLOY / "backup" / "Dockerfile").read_text())


if __name__ == "__main__":
    unittest.main()
