from __future__ import annotations

import json
import logging
import subprocess
import sys
from typing import Any, Optional

from models import MIDITarget

logger = logging.getLogger("intercom.midi")

try:
    import mido
except Exception as exc:  # pragma: no cover
    mido = None
    logger.warning("mido unavailable: %s", exc)


class MIDIBridge:
    """
    CoreMIDI output/input bridge for ProdCom-style hardware controller integration.
    Safely probes CoreMIDI availability in an isolated subprocess first so headless/sandboxed
    macOS sessions (CoreMIDI -10833) can never abort the main server process.
    """

    def __init__(self) -> None:
        self._out_ports: dict[str, Any] = {}
        self._coremidi_ok: Optional[bool] = None
        self._cached_ports: dict[str, list[str]] = {"inputs": [], "outputs": []}

    def _probe_safe(self) -> bool:
        if self._coremidi_ok is not None:
            return self._coremidi_ok
        if mido is None:
            self._coremidi_ok = False
            return False
        # On Windows/Linux or inside a PyInstaller frozen .exe, probe in-process
        # (subprocess with sys.executable in frozen mode would re-launch CommsHub.exe).
        if sys.platform != "darwin" or getattr(sys, "frozen", False):
            try:
                self._cached_ports = {
                    "inputs": list(mido.get_input_names()),
                    "outputs": list(mido.get_output_names()),
                }
                self._coremidi_ok = True
                return True
            except Exception as exc:
                logger.warning("MIDI probe failed: %s", exc)
                self._coremidi_ok = False
                self._cached_ports = {"inputs": [], "outputs": []}
                return False
        try:
            proc = subprocess.run(
                [
                    sys.executable,
                    "-c",
                    "import json, mido; print(json.dumps({'inputs': list(mido.get_input_names()), 'outputs': list(mido.get_output_names())}))",
                ],
                capture_output=True,
                text=True,
                timeout=3,
            )
            if proc.returncode == 0 and proc.stdout.strip():
                self._cached_ports = json.loads(proc.stdout.strip())
                self._coremidi_ok = True
                return True
        except Exception as exc:
            logger.warning("CoreMIDI probe failed: %s", exc)
        self._coremidi_ok = False
        self._cached_ports = {"inputs": [], "outputs": []}
        return False

    def list_ports(self) -> dict[str, list[str]]:
        if not self._probe_safe() or mido is None:
            return self._cached_ports
        try:
            self._cached_ports = {
                "inputs": list(mido.get_input_names()),
                "outputs": list(mido.get_output_names()),
            }
            return self._cached_ports
        except Exception as exc:
            logger.warning("Failed listing MIDI ports: %s", exc)
            return self._cached_ports

    def send(self, target: MIDITarget) -> tuple[bool, str]:
        if not self._probe_safe() or mido is None:
            return False, "CoreMIDI unavailable in current session"
        try:
            port_name = target.port_name
            if not port_name:
                outs = mido.get_output_names()
                if not outs:
                    return False, "No MIDI output ports available"
                port_name = outs[0]

            port = self._out_ports.get(port_name)
            if port is None or port.closed:
                port = mido.open_output(port_name)
                self._out_ports[port_name] = port

            if target.msg_type == "note_on":
                msg = mido.Message("note_on", channel=target.channel, note=target.note_or_cc, velocity=target.value)
            elif target.msg_type == "control_change":
                msg = mido.Message("control_change", channel=target.channel, control=target.note_or_cc, value=target.value)
            else:
                msg = mido.Message("program_change", channel=target.channel, program=target.note_or_cc)

            port.send(msg)
            info = f"MIDI -> {port_name} ({msg})"
            logger.info(info)
            return True, info
        except Exception as exc:
            err = f"MIDI error ({target.name}): {exc}"
            logger.error(err)
            return False, err

    def close(self) -> None:
        for p in self._out_ports.values():
            try:
                p.close()
            except Exception:
                pass
        self._out_ports.clear()
