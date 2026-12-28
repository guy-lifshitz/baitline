"""Early check behaviour of crapi-lab/verify-fence.sh.

The script runs with a PATH that holds only a temporary directory: symlinks to a few real
utilities plus fake sudo, iptables and docker. The real sudo and iptables are never called.
"""
import os
import shutil
import subprocess
import tempfile
import unittest

SCRIPT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "verify-fence.sh")
SCRIPT = os.path.normpath(SCRIPT)

REAL_TOOLS = ["bash", "dirname", "date", "head", "tail", "cat", "env", "id"]

FAKE_SUDO = r"""#!/usr/bin/env bash
echo "sudo $*" >> "$FAKE_LOG_DIR/sudo.log"
noprompt=0
if [ "${1:-}" = "-n" ]; then
  noprompt=1
  shift
fi
if [ "${FAKE_SUDO:-}" != ok ]; then
  if [ "$noprompt" = 1 ]; then
    echo "sudo: a password is required" >&2
  else
    echo "sudo: a terminal is required" >&2
  fi
  exit 1
fi
case "${1:-}" in
  true) exit 0 ;;
  iptables) exec iptables "${@:2}" ;;
  bash) echo "fence status: active"; exit 0 ;;
  *) exit 0 ;;
esac
"""

FAKE_IPTABLES = r"""#!/usr/bin/env bash
echo "iptables $*" >> "$FAKE_LOG_DIR/iptables.log"
if [ "$*" = "-S ARENA-OUT" ] && [ "${FAKE_RULES:-}" = yes ]; then
  echo "Chain ARENA-OUT (1 references)"
  exit 0
fi
if [ "${FAKE_RULES:-}" = yes ]; then
  case "$*" in
    "-L ARENA-FWD -v -n"|"-L ARENA-OUT -v -n")
      echo "  0     0 DROP all -- * * 0.0.0.0/0 0.0.0.0/0"
      exit 0
      ;;
  esac
fi
echo "iptables: fake failure for: $*" >&2
exit 1
"""

FAKE_DOCKER = r"""#!/usr/bin/env bash
echo "docker $*" >> "$FAKE_LOG_DIR/docker.log"
exit 1
"""


class VerifyFenceTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.bin = os.path.join(self._tmp.name, "bin")
        self.logs = os.path.join(self._tmp.name, "logs")
        os.makedirs(self.bin)
        os.makedirs(self.logs)
        for tool in REAL_TOOLS:
            real = shutil.which(tool)
            self.assertIsNotNone(real, tool)
            os.symlink(real, os.path.join(self.bin, tool))

    def _fake(self, name, body):
        path = os.path.join(self.bin, name)
        with open(path, "w") as f:
            f.write(body)
        os.chmod(path, 0o755)

    def _run(self, sudo=True, iptables=True, docker=True, env=None):
        if sudo:
            self._fake("sudo", FAKE_SUDO)
        if iptables:
            self._fake("iptables", FAKE_IPTABLES)
        if docker:
            self._fake("docker", FAKE_DOCKER)
        child_env = {"PATH": self.bin, "FAKE_LOG_DIR": self.logs}
        child_env.update(env or {})
        return subprocess.run(
            ["bash", SCRIPT],
            env=child_env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            universal_newlines=True,
            timeout=60,
            executable=shutil.which("bash"),
        )

    def _log(self, name):
        path = os.path.join(self.logs, name)
        if not os.path.exists(path):
            return []
        with open(path) as f:
            return f.read().splitlines()

    def _assert_single_line_failure(self, res, keyword):
        self.assertEqual(res.returncode, 2, res.stderr)
        lines = res.stderr.splitlines()
        self.assertEqual(len(lines), 1, res.stderr)
        self.assertTrue(lines[0].strip())
        self.assertIn(keyword, lines[0])
        self.assertNotIn("terminal is required", res.stderr)
        self.assertEqual(res.stdout, "")
        for call in self._log("sudo.log"):
            self.assertTrue(call.startswith("sudo -n "), call)
        self.assertEqual(self._log("docker.log"), [])

    def test_no_passwordless_sudo(self):
        res = self._run(env={"HOST_GW": "192.0.2.1", "FAKE_SUDO": "no", "FAKE_RULES": "yes"})
        self._assert_single_line_failure(res, "sudo")

    def test_no_sudo_binary(self):
        res = self._run(sudo=False, env={"HOST_GW": "192.0.2.1", "FAKE_RULES": "yes"})
        self._assert_single_line_failure(res, "sudo")

    def test_sudo_ok_but_no_iptables_binary(self):
        res = self._run(iptables=False, env={"HOST_GW": "192.0.2.1", "FAKE_SUDO": "ok"})
        self._assert_single_line_failure(res, "iptables")

    def test_no_arena_out_chain(self):
        res = self._run(env={"HOST_GW": "192.0.2.1", "FAKE_SUDO": "ok", "FAKE_RULES": "no"})
        self._assert_single_line_failure(res, "ARENA-OUT")
        self.assertIn("iptables -S ARENA-OUT", self._log("iptables.log"))

    def test_host_gw_unset_and_no_passwordless_sudo(self):
        res = self._run(env={"FAKE_SUDO": "no"})
        self._assert_single_line_failure(res, "sudo")

    def test_script_uses_no_absolute_tool_paths(self):
        with open(SCRIPT) as f:
            text = f.read()
        self.assertNotIn("/usr/bin/sudo", text)
        self.assertNotIn("/sbin/iptables", text)

    def test_rules_present_runs_probes(self):
        res = self._run(env={"HOST_GW": "192.0.2.1", "FAKE_SUDO": "ok", "FAKE_RULES": "yes"})
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("# fence evidence", res.stdout)
        self.assertIn("fence status: active", res.stdout)
        self.assertIn("skipped", res.stdout)
        self.assertIn("== drop counters", res.stdout)
        self.assertNotIn("Chain ARENA-OUT", res.stdout)
        self.assertTrue(
            any(c.startswith("docker image inspect") for c in self._log("docker.log")),
            self._log("docker.log"),
        )


if __name__ == "__main__":
    unittest.main()
