import os
from pathlib import Path
import subprocess
import tempfile
import unittest

SCRIPT = Path(__file__).resolve().parents[1] / 'native.sh'


class InicioNativo(unittest.TestCase):
    def ejecutar(self, codigo):
        with tempfile.TemporaryDirectory(prefix='glamour-native-') as temporal:
            entorno = dict(os.environ, NATIVE_RUNTIME_DIR=temporal)
            return subprocess.run(
                ['bash', '-c', 'source "$1"\n' + codigo, 'prueba', str(SCRIPT)],
                env=entorno, text=True, capture_output=True, timeout=15,
            )

    def test_directorio_y_ciclo_de_proceso(self):
        resultado = self.ejecutar('''
trap 'stop_one prueba >/dev/null' EXIT
launch prueba "$PID_DIR" bash -c 'pwd; exec sleep 30' || exit 1
[[ "$(head -n 1 "$(log_file prueba)")" == "$PID_DIR" ]] || exit 2
running prueba || exit 3
stop_one prueba
! running prueba
''')
        self.assertEqual(resultado.returncode, 0, resultado.stderr)

    def test_fallo_de_proceso_no_anuncia_exito(self):
        resultado = self.ejecutar('launch prueba "$PID_DIR" bash -c "exit 7"')
        self.assertNotEqual(resultado.returncode, 0)
        self.assertIn('terminó', resultado.stderr)

    def test_puerto_ocupado_impide_iniciar(self):
        resultado = self.ejecutar('''
running() { return 1; }
ss() { printf 'LISTEN\n'; }
verificar_puertos
''')
        self.assertNotEqual(resultado.returncode, 0)
        self.assertIn('ocupado', resultado.stderr)

    def test_fallo_de_arranque_se_propaga(self):
        resultado = self.ejecutar('''
require_cmd() { return 0; }
verificar_puertos() { return 0; }
native_env() { return 0; }
prepare_infra() { return 0; }
sincronizar_catalogo() { return 0; }
launch() { return 1; }
start_all
''')
        self.assertNotEqual(resultado.returncode, 0)
        self.assertNotIn('stack nativo listo', resultado.stdout)

    def test_env_con_espacios_no_ejecuta_comandos(self):
        resultado = self.ejecutar('''
ENV_FILE="$PID_DIR/prueba.env"
cat > "$ENV_FILE" <<'ENV'
SCOPE=openid profile email
TEXTO="valor con espacios"
LITERAL=$(touch /tmp/glamour-no-ejecutar)
ENV
native_env || exit 1
[[ "$SCOPE" == 'openid profile email' && "$TEXTO" == 'valor con espacios' && "$LITERAL" == '$(touch /tmp/glamour-no-ejecutar)' ]]
''')
        self.assertEqual(resultado.returncode, 0, resultado.stderr)

    def test_compatibilidad_valkey(self):
        resultado = self.ejecutar('''
command() {
  if [[ "$1" == '-v' ]]; then
    [[ "$2" == 'valkey-cli' || "$2" == 'valkey-server' ]]
  else
    builtin command "$@"
  fi
}
valkey-cli() { [[ "$1" == 'ping' ]] && printf 'PONG'; }
valkey-server() { [[ "$1" == '--version' ]] && printf 'Valkey'; }
[[ "$(cliente_redis ping)" == 'PONG' ]] || exit 1
[[ "$(servidor_redis --version)" == 'Valkey' ]]
''')
        self.assertEqual(resultado.returncode, 0, resultado.stderr)

    def test_indice_fallido_impide_anunciar_arranque(self):
        resultado = self.ejecutar('''
require_cmd() { return 0; }
verificar_puertos() { return 0; }
native_env() { return 0; }
prepare_infra() { return 0; }
sincronizar_catalogo() { return 1; }
launch() { printf 'no debe iniciar'; }
start_all
''')
        self.assertNotEqual(resultado.returncode, 0)
        self.assertNotIn('no debe iniciar', resultado.stdout)
        self.assertNotIn('stack nativo listo', resultado.stdout)

    def test_health_timeout_falla(self):
        resultado = self.ejecutar('NATIVE_START_TIMEOUT=0 esperar_http prueba http://127.0.0.1:1')
        self.assertNotEqual(resultado.returncode, 0)
        self.assertIn('no respondió', resultado.stderr)


if __name__ == '__main__':
    unittest.main()
