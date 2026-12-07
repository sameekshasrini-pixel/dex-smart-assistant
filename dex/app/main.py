"""Application entrypoint for DEX."""

from __future__ import annotations

import argparse
import sys

from dex.app.lifecycle import DexLifecycle


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="DEX — Personal AI Desktop Assistant")
    parser.add_argument(
        "--check",
        action="store_true",
        help="Run headless startup & subsystem health check without launching GUI.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)

    if args.check:
        lifecycle = DexLifecycle()
        lifecycle.startup()
        status = lifecycle.get_status(probe_network=False)
        print(
            f"DEX check OK | os={status.os_name} | modifier={status.primary_modifier} | "
            f"mode={status.listening_mode} | db={lifecycle.db_path}"
        )
        lifecycle.shutdown()
        return 0

    from PySide6.QtWidgets import QApplication
    from dex.ui.dashboard import DexLogoBadge, MainDashboard

    app = QApplication.instance() or QApplication(sys.argv)
    app.setApplicationName("DEX")
    app.setOrganizationName("DEX")
    app.setWindowIcon(DexLogoBadge.create_app_icon(64))
    app.setQuitOnLastWindowClosed(True)

    lifecycle = DexLifecycle()
    lifecycle.startup()

    if app.platformName() == "offscreen":
        lifecycle.logger.warning(
            "Qt platform plugin is 'offscreen' (QT_QPA_PLATFORM=offscreen). "
            "No visible desktop window can appear in offscreen mode."
        )

    window: MainDashboard | None = None
    try:
        window = MainDashboard(lifecycle)
        window.show_on_startup()
        lifecycle.logger.info(
            "DEX GUI started (qpa=%s, dashboard_visible=%s, overlay_visible=%s)",
            app.platformName(),
            window.isVisible(),
            window._overlay.isVisible(),
        )
        return app.exec()
    except Exception:
        lifecycle.logger.exception("Fatal error while launching DEX GUI.")
        raise
    finally:
        if window is not None:
            window.close()
        lifecycle.shutdown()


if __name__ == "__main__":
    raise SystemExit(main())
