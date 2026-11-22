import os
from pathlib import Path
import subprocess
import tempfile
import unittest

SCRIPT = Path(__file__).resolve().parents[1] / 'native.sh'


class NativeStart(unittest.TestCase):
    def run_script(self, code):
        with tempfile.TemporaryDirectory(prefix='glamour-native-') as tmp_dir:
            env = dict(os.environ, NATIVE_RUNTIME_DIR=tmp_dir)
            return subprocess.run(
                ['bash', '-c', 'source "$1"\n' + code, 'sample', str(SCRIPT)],
                env=env, text=True, capture_output=True, timeout=15,
            )

    def test_directory_and_process_lifecycle(self):
        result = self.run_script('''
trap 'stop_one sample >/dev/null' EXIT
launch sample "$PID_DIR" bash -c 'pwd; exec sleep 30' || exit 1
[[ "$(head -n 1 "$(log_file sample)")" == "$PID_DIR" ]] || exit 2
running sample || exit 3
stop_one sample
! running sample
''')
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_process_failure_does_not_report_success(self):
        result = self.run_script('launch sample "$PID_DIR" bash -c "exit 7"')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('exited', result.stderr)

    def test_busy_port_prevents_start(self):
        result = self.run_script('''
running() { return 1; }
ss() { printf 'LISTEN\n'; }
check_ports
''')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('taken', result.stderr)

    def test_startup_failure_propagates(self):
        result = self.run_script('''
require_cmd() { return 0; }
check_ports() { return 0; }
native_env() { return 0; }
prepare_infra() { return 0; }
sync_catalog() { return 0; }
launch() { return 1; }
start_all
''')
        self.assertNotEqual(result.returncode, 0)
        self.assertNotIn('native stack ready', result.stdout)

    def test_env_with_spaces_does_not_run_commands(self):
        result = self.run_script('''
ENV_FILE="$PID_DIR/sample.env"
cat > "$ENV_FILE" <<'ENV'
SCOPE=openid profile email
TEXT="value with spaces"
LITERAL=$(touch /tmp/glamour-do-not-run)
ENV
native_env || exit 1
[[ "$SCOPE" == 'openid profile email' && "$TEXT" == 'value with spaces' && "$LITERAL" == '$(touch /tmp/glamour-do-not-run)' ]]
''')
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_valkey_compatibility(self):
        result = self.run_script('''
command() {
  if [[ "$1" == '-v' ]]; then
    [[ "$2" == 'valkey-cli' || "$2" == 'valkey-server' ]]
  else
    builtin command "$@"
  fi
}
valkey-cli() { [[ "$1" == 'ping' ]] && printf 'PONG'; }
valkey-server() { [[ "$1" == '--version' ]] && printf 'Valkey'; }
[[ "$(redis_client ping)" == 'PONG' ]] || exit 1
[[ "$(redis_server --version)" == 'Valkey' ]]
''')
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_failed_index_prevents_reporting_startup(self):
        result = self.run_script('''
require_cmd() { return 0; }
check_ports() { return 0; }
native_env() { return 0; }
prepare_infra() { return 0; }
sync_catalog() { return 1; }
launch() { printf 'must not start'; }
start_all
''')
        self.assertNotEqual(result.returncode, 0)
        self.assertNotIn('must not start', result.stdout)
        self.assertNotIn('native stack ready', result.stdout)

    def test_health_timeout_fails(self):
        result = self.run_script('NATIVE_START_TIMEOUT=0 wait_http sample http://127.0.0.1:1')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('did not answer', result.stderr)


    def test_reused_pid_does_not_count_as_running(self):
        result = self.run_script('''
sleep 30 & other=$!
trap 'kill $other' EXIT
printf '%s 1\\n' "$other" > "$(pid_file sample)"
! running sample || exit 1
printf '%s %s\\n' "$other" "$(process_start_time "$other")" > "$(pid_file sample)"
running sample || exit 2
printf '%s\\n' "$other" > "$(pid_file sample)"
running sample
''')
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_unknown_service_stops_nothing(self):
        result = self.run_script('''
stop_one() { printf 'must not stop'; }
restart_one nonexistent
''')
        self.assertEqual(result.returncode, 2)
        self.assertIn('Unknown service', result.stderr)
        self.assertNotIn('must not stop', result.stdout)

    def test_logs_without_file_fails(self):
        result = self.run_script('show_logs api')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('There is no log', result.stderr)

    def test_log_rotation(self):
        result = self.run_script('''
NATIVE_LOG_MAX_MB=0
printf 'old' > "$(log_file sample)"
rotate_log sample
[[ ! -f "$(log_file sample)" && "$(cat "$(log_file sample).1")" == old ]]
''')
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_npm_installs_only_when_needed(self):
        result = self.run_script('''
app="$PID_DIR/app"; mkdir -p "$app"
printf '{}' > "$app/package.json"; printf '{}' > "$app/package-lock.json"
npm() { printf '%s\\n' "$1" >> "$PID_DIR/calls"; mkdir -p node_modules; touch node_modules/.package-lock.json; }
ensure_npm "$app" || exit 1
[[ "$(cat "$PID_DIR/calls")" == ci ]] || exit 2
ensure_npm "$app" || exit 3
[[ "$(wc -l < "$PID_DIR/calls")" -eq 1 ]] || exit 4
touch -d '+1 min' "$app/package-lock.json"
ensure_npm "$app" || exit 5
[[ "$(wc -l < "$PID_DIR/calls")" -eq 2 ]]
''')
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_npm_disabled_fails_with_message(self):
        result = self.run_script('''
NATIVE_NPM_INSTALL=0
app="$PID_DIR/app"; mkdir -p "$app"; printf '{}' > "$app/package.json"
ensure_npm "$app"
''')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('NATIVE_NPM_INSTALL=0', result.stderr)


if __name__ == '__main__':
    unittest.main()
