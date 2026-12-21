"""Qt Linguist translation loading for future desktop locale catalogs.

UI text should be wrapped with ``QCoreApplication.translate(context, source)``
as it is touched. Catalogs are compiled ``.qm`` files named
``netbridge_<locale>.qm`` under ``ui/i18n/``; no translated catalog is bundled yet.
"""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QCoreApplication, QLocale, QTranslator

CATALOG_DIR = Path(__file__).with_name("i18n")


def tr(context: str, source: str) -> str:
    """Translate a UI source string through the installed Qt translator."""
    return QCoreApplication.translate(context, source)


def install_translation(app, locale_name: str | None = None) -> QTranslator | None:
    """Install a matching catalog when present; otherwise retain source English."""
    locale_name = locale_name or QLocale.system().name()
    candidates = (locale_name, locale_name.split("_", 1)[0])
    for locale in dict.fromkeys(candidates):
        translator = QTranslator(app)
        if translator.load(str(CATALOG_DIR / f"netbridge_{locale}.qm")):
            app.installTranslator(translator)
            return translator
    return None
