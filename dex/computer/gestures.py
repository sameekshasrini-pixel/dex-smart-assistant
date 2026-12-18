"""APDS-9960 Arduino serial gesture controller (scroll & volume control)."""

from __future__ import annotations

import logging
import threading
import time
from typing import Any, Callable

from dex.app.configuration import DexConfig
from dex.computer.mouse import MouseController
from dex.computer.system_controls import adjust_system_volume
from dex.platforms.base import PlatformAdapter
from dex.security.permissions import PermissionManager

logger = logging.getLogger("dex.computer.gestures")

VALID_GESTURES: tuple[str, ...] = ("UP", "DOWN", "LEFT", "RIGHT")


def discover_gesture_port() -> str | None:
    """Auto-detect an Arduino / USB-to-Serial COM port if pyserial is available."""
    try:
        from serial.tools import list_ports  # type: ignore[import-not-found]
    except Exception:
        return None

    ports = list(list_ports.comports())
    if not ports:
        return None

    preferred_keywords = ("ch340", "arduino", "usb-serial", "usb serial", "cp210", "ftdi")
    for port in ports:
        desc = f"{getattr(port, 'description', '')} {getattr(port, 'manufacturer', '')}".lower()
        if any(kw in desc for kw in preferred_keywords):
            return str(port.device)
    return str(ports[0].device)


class GestureController:
    """Background serial listener translating APDS-9960 gestures into scroll and volume actions."""

    def __init__(
        self,
        config: DexConfig,
        permissions: PermissionManager,
        mouse: MouseController,
        platform: PlatformAdapter,
        simulate: bool = False,
        cooldown_sec: float = 0.4,
        on_status: Callable[[str, str], None] | None = None,
        on_gesture: Callable[[str], None] | None = None,
    ) -> None:
        self._config = config
        self._permissions = permissions
        self._mouse = mouse
        self._platform = platform
        self.simulate = simulate
        self.cooldown_sec = cooldown_sec
        self._on_status = on_status
        self._on_gesture = on_gesture

        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._serial: Any | None = None
        self._lock = threading.Lock()
        self._last_trigger: float = 0.0

        self.status: str = "Off"
        self.connected_port: str = ""
        self.last_gesture: str = ""

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive() and not self._stop_event.is_set()

    def _is_simulated(self) -> bool:
        return bool(self.simulate or self._mouse.simulate or self._config.general.dry_run_mode)

    def _emit_status(self, status: str, port: str = "") -> None:
        self.status = status
        self.connected_port = port
        if self._on_status is not None:
            try:
                self._on_status(status, port)
            except Exception:
                pass

    def _resolve_port(self) -> str | None:
        configured = (self._config.computer.gesture_port or "auto").strip()
        if configured and configured.lower() != "auto":
            return configured
        return discover_gesture_port()

    def start(self) -> tuple[bool, str]:
        """Start the background APDS-9960 serial reader thread."""
        if self._permissions.get_state("keyboard_mouse") == "denied":
            return False, "Keyboard/Mouse permission is set to 'denied' in Permissions Centre."
        if self.running:
            return True, f"Gesture control already running ({self.status})."

        if not self._is_simulated():
            try:
                import serial  # noqa: F401  # type: ignore[import-not-found]
            except ImportError:
                return False, "pyserial is not installed. Run: pip install pyserial"

        self._stop_event.clear()
        resolved = self._resolve_port()
        self._emit_status("Connecting...", resolved or "")

        self._thread = threading.Thread(target=self._loop, daemon=True, name="dex-gestures")
        self._thread.start()
        detail = f"Gesture control started on {resolved}." if resolved else "Gesture control started (waiting for Arduino USB)."
        return True, detail

    def stop(self) -> None:
        """Stop the gesture reader thread and close any active serial port."""
        self._stop_event.set()
        with self._lock:
            ser = self._serial
            self._serial = None
        if ser is not None:
            try:
                ser.close()
            except Exception:
                pass
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=1.5)
        self._thread = None
        self._emit_status("Off", "")

    def _scroll_page(self, amount: int) -> None:
        if self._is_simulated():
            self._mouse.scroll(5 if amount > 0 else -5)
            return
        try:
            import pyautogui  # type: ignore[import-not-found]

            pyautogui.FAILSAFE = False
            pyautogui.PAUSE = 0.05
            screen_w, screen_h = pyautogui.size()
            x, y = pyautogui.position()
            if x < 150 or x > screen_w - 150 or y < 120 or y > screen_h - 120:
                pyautogui.moveTo(screen_w // 2, screen_h // 2)
            pyautogui.scroll(amount)
            return
        except Exception:
            self._mouse.scroll(5 if amount > 0 else -5)

    def handle_gesture(self, raw_gesture: str) -> bool:
        """Validate, debounce, and execute a single gesture line from the APDS-9960."""
        gesture = raw_gesture.strip().upper()
        if gesture not in VALID_GESTURES:
            return False
        if self._permissions.get_state("keyboard_mouse") == "denied":
            return False

        now = time.monotonic()
        if now - self._last_trigger < self.cooldown_sec:
            return False
        self._last_trigger = now
        self.last_gesture = gesture

        if gesture == "UP":
            self._scroll_page(700)
        elif gesture == "DOWN":
            self._scroll_page(-700)
        elif gesture == "RIGHT":
            adjust_system_volume(self._platform.os_name, "up", steps=5, simulate=self._is_simulated())
        elif gesture == "LEFT":
            adjust_system_volume(self._platform.os_name, "down", steps=5, simulate=self._is_simulated())

        if self._on_gesture is not None:
            try:
                self._on_gesture(gesture)
            except Exception:
                pass
        return True

    def _loop(self) -> None:
        if self._is_simulated():
            self._emit_status("Simulated", self._resolve_port() or "SIM")
            while not self._stop_event.is_set():
                self._stop_event.wait(0.2)
            return

        import serial  # type: ignore[import-not-found]

        baud = max(1200, int(self._config.computer.gesture_baud or 9600))
        while not self._stop_event.is_set():
            port = self._resolve_port()
            if not port:
                self._emit_status("Waiting for sensor", "")
                self._stop_event.wait(2.5)
                continue

            try:
                self._emit_status(f"Connecting ({port})", port)
                with serial.Serial(port, baud, timeout=0.5) as ser:
                    with self._lock:
                        self._serial = ser
                    # Allow Arduino Uno CH340 auto-reset to finish before flushing buffer
                    if self._stop_event.wait(2.0):
                        break
                    try:
                        ser.reset_input_buffer()
                    except Exception:
                        pass
                    self._emit_status(f"Connected ({port})", port)
                    logger.info("APDS-9960 gesture sensor connected on %s at %d baud", port, baud)

                    while not self._stop_event.is_set():
                        raw_bytes = ser.readline()
                        if not raw_bytes:
                            continue
                        line = raw_bytes.decode("utf-8", errors="ignore").strip().upper()
                        if not line:
                            continue
                        if line in VALID_GESTURES:
                            logger.debug("APDS-9960 gesture: %s", line)
                            self.handle_gesture(line)
                        else:
                            logger.debug("APDS-9960 status: %s", line)
            except Exception as exc:
                if self._stop_event.is_set():
                    break
                logger.debug("APDS-9960 serial waiting on %s: %s", port, exc)
                self._emit_status("Disconnected (retrying)", port)
                self._stop_event.wait(2.5)
            finally:
                with self._lock:
                    self._serial = None
