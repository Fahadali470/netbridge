import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from netbridge.ui.i18n import install_translation, tr


def test_translation_loader_falls_back_to_source_text():
    app = QApplication.instance() or QApplication([])
    assert install_translation(app, "zz_ZZ") is None
    assert tr("NetBridgeTest", "Source text") == "Source text"
