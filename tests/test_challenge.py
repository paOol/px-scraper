"""The solver. Class Challenge is ported from sharp-search tests/test.py (MIT). It needs bin/challenge, so it runs in the image."""

import os
import resource
import unittest
from unittest import mock

from app import challenge
from app.config import settings

from .site import BOT_CHECK


@unittest.skipUnless(os.path.exists(settings.challenge_bin), "needs the solver binary: run the tests in the image")
class Challenge(unittest.TestCase):
    def run_scripts(self, html):
        return challenge.run_scripts("https://site.test/checked", html)

    def test_solves_bot_check(self):
        self.assertEqual(self.run_scripts(BOT_CHECK.decode()), {"method": "GET", "url": "https://site.test/checked?solution=abab", "cookie": "passed=1"})

    def test_page_without_navigation(self):
        self.assertEqual(self.run_scripts("<p>Text</p><script>document.title = 'x'</script>"), {})

    def test_memory_is_limited(self):
        # Arrays are on the JavaScript heap; typed arrays are outside it.
        for script in ["const kept = []; for (;;) kept.push(new Array(1e6).fill(Math.random()))",
                       "const kept = []; for (;;) kept.push(new Uint8Array(5e7).fill(1))"]:
            with self.subTest(script):
                self.assertFalse(self.run_scripts(f"<script>{script}</script>"))
        self.assertLess(resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss, settings.challenge_kb)

    def test_time_is_limited(self):
        with mock.patch.object(settings, "challenge_seconds", 1):
            self.assertIsNone(self.run_scripts("<script>for (;;);</script>"))

    def test_no_file_or_network_access_after_escaping_vm(self):
        html = ('<script>const host = document.constructor.constructor("return globalThis")(); const tried = [];'
                'try { host.Deno.readTextFileSync("/etc/hostname"); tried.push("read") } catch (e) { tried.push(e.name) }'
                'host.fetch("https://example.com/").then(() => tried.push("fetched"), (e) => tried.push(e.name)).then(() => location.href = "/?" + tried.join(","))</script>')
        self.assertEqual(self.run_scripts(html)["url"], "https://site.test/?NotCapable,NotCapable")

    def test_no_process_access_after_escaping_vm(self):
        html = ('<script>const host = document.constructor.constructor("return globalThis")(); let tried;'
                'try { new host.Deno.Command("/bin/sh", {args: ["-c", "id"]}).outputSync(); tried = "ran" } catch (e) { tried = e.name }'
                'location.href = "/?" + tried</script>')
        self.assertEqual(self.run_scripts(html)["url"], "https://site.test/?NotCapable")


class Missing(unittest.TestCase):
    def test_solver_that_does_not_start_gives_no_navigation(self):
        with mock.patch.object(settings, "challenge_bin", "/nonexistent/challenge"):
            self.assertIsNone(challenge.run_scripts("https://site.test/", "<script></script>"))


if __name__ == "__main__":
    unittest.main()
