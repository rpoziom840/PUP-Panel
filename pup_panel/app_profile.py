"""Wybór lokalnej bazy i ustawień programu."""

import os
from pathlib import Path

from PySide6.QtCore import QSettings, QStandardPaths


def test_directory():
    value = os.environ.get("PUP_PANEL_DATA_DIR")
    return Path(value).expanduser().resolve() if value else None


def default_test_directory():
    return standard_data_directory() / "Test"


def standard_data_directory():
    return Path(QStandardPaths.writableLocation(QStandardPaths.StandardLocation.GenericDataLocation)) / "PUP Panel"


def data_directory():
    return test_directory() or standard_data_directory()


def settings(*, ini=False):
    profile = test_directory()
    if profile is not None:
        return QSettings(str(profile / "settings.ini"), QSettings.Format.IniFormat)
    if ini:
        return QSettings(QSettings.Format.IniFormat, QSettings.Scope.UserScope, "PUP Panel", "PUP Panel")
    return QSettings("PUP Panel", "PUP Panel")
