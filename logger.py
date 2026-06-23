"""
Logger JSON estructurado para scripts de importacion y operacion de GLAMOUR.

Diseno:
  - Salida JSON line-oriented en pipe (capturable por Loki / start.sh).
  - Pretty en TTY con colores por nivel.
  - Niveles: debug, info, warn, error.
  - PII redactada por defecto (defense in depth, igual que el backend Go).
  - Campos enriquecidos: service, script, run_id (UUID), op (apply|dry-run).
  - Compatible con argparse y logging stdlib si se requiere.

Uso canonico:
  import argparse
  from logger import setup_logger

  parser = argparse.ArgumentParser()
  parser.add_argument("--apply", action="store_true")
  parser.add_argument("--dry-run", dest="dry_run", action="store_true", default=True)
  args = parser.parse_args()

  log = setup_logger("ops.import", level="INFO", run_id=True,
                     fields={"brand": "atenea-profesional", "op": "apply" if args.apply else "dry-run"})
  log.info("import.start", products=120, source="ateneaprofesional.com")
  log.error("import.product_failed", slug=slug, err=str(e))

El contrato de campos:
  - _timestamp   ISO8601 con microsegundos y TZ (UTC)
  - level        debug | info | warn | error
  - service      nombre del script (e.g. "ops.import")
  - message      nombre del evento en snake_case (e.g. "import.product_failed")
  - ... campos arbitrarios

PII redactada: emails, tarjetas (4-4-4-4 / 4-6-5 / 13-19 digitos),
keys sensibles (password, token, pin, authorization, cookie, secret, api_key,
client_secret, access_token, refresh_token, session_id, csrf).
"""

from __future__ import annotations

import json
import os
import re
import sys
import time
import uuid
from datetime import datetime, timezone
from typing import Any

# ── PII patterns (mirror de pkg/observability/pii.go) ──────────────────────
EMAIL_RE = re.compile(r"[a-z0-9._%+\-]+@[a-z0-9.\-]+\.[a-z]{2,}")
CARD_RE = re.compile(
    r"\b(?:\d{13,19}|\d{4}[ \-]\d{4}[ \-]\d{4}[ \-]\d{4}|\d{4}[ \-]\d{6}[ \-]\d{5})\b"
)
SENSITIVE_KEY_RE = re.compile(
    r"(?i)(password|token|pin|authorization|cookie|secret|api[-_]?key|"
    r"client[-_]?secret|access[-_]?token|refresh[-_]?token|session[-_]?id|csrf)"
)
KEEP_KEYS = {"transaction_id", "service", "level", "message", "_timestamp", "run_id", "script"}
REDACTED = "[REDACTED]"

# ── Colores ANSI (solo cuando pretty y TTY) ────────────────────────────────
_RESET = "\033[0m"
_DIM = "\033[2m"
_BOLD = "\033[1m"
_GREY = "\033[38;5;240m"
_CYAN = "\033[38;5;51m"
_GREEN = "\033[38;5;46m"
_YELLOW = "\033[38;5;226m"
_RED = "\033[38;5;196m"
_MAGENTA = "\033[38;5;201m"
_BLUE = "\033[38;5;33m"

_LEVEL_STYLE = {
    "debug": (_GREY, "DBG"),
    "info": (_CYAN, "INF"),
    "warn": (_YELLOW, "WRN"),
    "error": (_RED, "ERR"),
}


def _redact(value: Any) -> Any:
    if isinstance(value, str):
        if not value:
            return value
        v = EMAIL_RE.sub(REDACTED, value)
        v = CARD_RE.sub(REDACTED, v)
        return v
    if isinstance(value, dict):
        return _redact_dict(value)
    if isinstance(value, (list, tuple)):
        return type(value)(_redact(v) for v in value)
    return value


def _redact_dict(d: dict) -> dict:
    out = {}
    for k, v in d.items():
        if k in KEEP_KEYS:
            out[k] = v
            continue
        if SENSITIVE_KEY_RE.search(str(k)):
            continue
        out[k] = _redact(v)
    return out


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def _now_hms() -> str:
    return datetime.now().strftime("%H:%M:%S")


def _is_tty() -> bool:
    try:
        return sys.stderr.isatty() and os.environ.get("LOG_FORCE_JSON") is None
    except Exception:
        return False


def _emit_json(record: dict, stream) -> None:
    try:
        line = json.dumps(record, ensure_ascii=False, default=str, separators=(",", ":"))
    except (TypeError, ValueError):
        line = json.dumps({"_timestamp": _now_iso(), "level": "error",
                           "service": "ops.logger", "message": "serialize_failed"})
    stream.write(line + "\n")
    stream.flush()


def _emit_pretty(record: dict, stream) -> None:
    level = record.get("level", "info")
    color, label = _LEVEL_STYLE.get(level, (_CYAN, level.upper()[:3]))
    ts = _now_hms()
    msg = record.get("message", "")
    service = record.get("service", "")
    run_id = record.get("run_id", "")

    head = f"{_DIM}{ts}{_RESET} {color}{_BOLD}{label}{_RESET} {color}{msg}{_RESET}"
    if service:
        head += f" {_DIM}{service}{_RESET}"

    fields = {k: v for k, v in record.items()
              if k not in {"_timestamp", "level", "message", "service", "run_id"}}
    if run_id:
        head += f" {_DIM}run={run_id[:8]}{_RESET}"

    if fields:
        body = " ".join(f"{_BLUE}{k}{_RESET}={_MAGENTA}{_render_field(v)}{_RESET}"
                        for k, v in fields.items())
        stream.write(f"{head}  {body}\n")
    else:
        stream.write(f"{head}\n")
    stream.flush()


def _render_field(v: Any) -> str:
    if isinstance(v, (dict, list, tuple)):
        try:
            return json.dumps(v, ensure_ascii=False, default=str)
        except Exception:
            return repr(v)
    return str(v)


class Logger:
    """Logger JSON/Pretty para scripts Python. Thread-unsafe (un script = un logger)."""

    def __init__(self, service: str, level: str = "INFO", pretty: bool | None = None,
                 base_fields: dict | None = None, stream=None,
                 redact_pii: bool = True) -> None:
        self.service = service
        self.level = self._parse_level(level)
        self.pretty = _is_tty() if pretty is None else pretty
        self.base = dict(base_fields or {})
        self.stream = stream or sys.stderr
        self.redact_pii = redact_pii

    @staticmethod
    def _parse_level(s: str) -> int:
        return {"debug": 10, "info": 20, "warn": 30, "error": 40}.get(s.lower(), 20)

    def _should(self, level: int) -> bool:
        return level >= self.level

    def _emit(self, level: str, message: str, fields: dict | None = None,
              exc_info: Any = None) -> None:
        if not self._should(self._parse_level(level)):
            return
        record: dict[str, Any] = {"_timestamp": _now_iso(), "level": level,
                                  "service": self.service, "message": message}
        merged = {**self.base, **(fields or {})}
        if exc_info is not None:
            merged["error_name"] = type(exc_info).__name__
            merged["error"] = str(exc_info)
        if self.redact_pii:
            merged = _redact_dict(merged)
        record.update(merged)
        if self.pretty:
            _emit_pretty(record, self.stream)
        else:
            _emit_json(record, self.stream)

    # ── API publica ────────────────────────────────────────────────────────
    def debug(self, message: str, **fields) -> None:
        self._emit("debug", message, fields)

    def info(self, message: str, **fields) -> None:
        self._emit("info", message, fields)

    def warn(self, message: str, **fields) -> None:
        self._emit("warn", message, fields)

    def error(self, message: str, err: BaseException | None = None, **fields) -> None:
        self._emit("error", message, fields, exc_info=err)

    def child(self, **fields) -> "Logger":
        return Logger(service=self.service, level=str(self.level), pretty=self.pretty,
                      base_fields={**self.base, **fields}, stream=self.stream,
                      redact_pii=self.redact_pii)

    def with_op(self, op: str, **fields) -> "Logger":
        return self.child(op=op, **fields)


def setup_logger(service: str | None = None, level: str | None = None,
                 run_id: bool = True, pretty: bool | None = None,
                 **fields) -> Logger:
    """
    Configura el logger canonico del script.

      service: nombre logico (e.g. "ops.import", "ops.normalize"). Default = nombre del script.
      level:   "DEBUG" | "INFO" | "WARN" | "ERROR". Default = INFO o LOG_LEVEL env.
      run_id:  si True, genera un UUID v4 corto y lo anade a cada entrada.
      pretty:  forzar pretty/JSON. Default = autodetectar TTY.
      **fields: campos base (brand, op, source, etc.) presentes en cada entrada.
    """
    if service is None:
        service = "ops." + os.path.splitext(os.path.basename(sys.argv[0] or "script"))[0]
    lvl = (level or os.environ.get("LOG_LEVEL") or "INFO").upper()
    if pretty is None:
        pretty = _is_tty()
    base: dict[str, Any] = dict(fields)
    if run_id:
        base["run_id"] = uuid.uuid4().hex
    base.setdefault("script", os.path.basename(sys.argv[0] or "script"))
    return Logger(service=service, level=lvl, pretty=pretty, base_fields=base)


def log_progress(log: Logger, done: int, total: int, label: str = "items",
                 every: int = 50) -> None:
    """Helper para reportar progreso periodico. Solo emite cada `every` items."""
    if total <= 0:
        return
    if done % every == 0 or done == total:
        pct = (done / total) * 100
        log.info("progress.update", done=done, total=total, pct=round(pct, 1), label=label)


def section(log: Logger, title: str) -> None:
    """Linea separadora visual para inicio/fin de fase."""
    log.info("section.start", title=title)


def install_print_shim(log: Logger) -> None:
    """
    Redirige `print()` al logger para scripts legacy.

    Convierte cualquier `print(...)` que el script haga despues de llamar
    esta funcion en una entrada `log.print` con level=info, conservando
    los kwargs de `print` (sep, end). No intercepta prints a `file=` ni
    streams distintos de stdout/stderr.

    Uso en scripts existentes (compatibilidad hacia atras):
        from logger import setup_logger, install_print_shim
        log = setup_logger("ops.mi_script")
        install_print_shim(log)
        # ... resto del script sin cambios ...
    """
    import builtins

    def _shim(*args, file=None, **kwargs):
        if file is not None and file not in (None, sys.stdout, sys.stderr):
            return builtins._original_print(*args, file=file, **kwargs)
        level = "error" if file is sys.stderr else "info"
        sep = kwargs.get("sep", " ")
        msg = sep.join(str(a) for a in args) if args else ""
        log._emit(level, "print", {"text": msg, "stream": "stderr" if file is sys.stderr else "stdout"})

    if not hasattr(builtins, "_original_print"):
        builtins._original_print = builtins.print
    builtins.print = _shim
