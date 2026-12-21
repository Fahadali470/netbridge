"""Static checks of the Android skeleton that can run without an Android SDK. They do NOT prove the app builds."""

import re
import tomllib
import xml.etree.ElementTree as ET
from pathlib import Path

from netbridge import __version__

ANDROID = Path(__file__).resolve().parents[2] / "android"
NS = "{http://schemas.android.com/apk/res/android}"


def gradle_text() -> str:
    return (ANDROID / "app" / "build.gradle.kts").read_text(encoding="utf-8")


def test_version_matches_desktop():
    assert re.search(r'versionName = "([^"]+)"', gradle_text()).group(1) == __version__


def test_min_sdk_matches_adr_0007():
    assert "minSdk = 29" in gradle_text()


def test_manifest_requests_only_expected_permissions_and_blocks_backup():
    root = ET.parse(ANDROID / "app/src/main/AndroidManifest.xml").getroot()
    perms = {p.get(f"{NS}name") for p in root.findall("uses-permission")}
    assert perms == {
        "android.permission.INTERNET",
        "android.permission.ACCESS_NETWORK_STATE",
        "android.permission.POST_NOTIFICATIONS",
    }
    app = root.find("application")
    assert app.get(f"{NS}allowBackup") == "false" and app.get(f"{NS}usesCleartextTraffic") == "false"
    assert app.find("activity").get(f"{NS}exported") == "true"  # the launcher activity must be exported


def test_all_xml_resources_are_well_formed_and_referenced_files_exist():
    for p in (ANDROID / "app/src/main").rglob("*.xml"):
        ET.parse(p)
    manifest = (ANDROID / "app/src/main/AndroidManifest.xml").read_text(encoding="utf-8")
    for ref in re.findall(r"@(xml|mipmap|string|style)/(\w[\w.]*)", manifest):
        kind, name = ref
        if kind == "xml":
            assert (ANDROID / f"app/src/main/res/xml/{name}.xml").exists()
        elif kind == "mipmap":
            assert list((ANDROID / "app/src/main/res").glob(f"mipmap*/{name}.xml"))
        elif kind == "string":
            assert f'name="{name}"' in (ANDROID / "app/src/main/res/values/strings.xml").read_text(encoding="utf-8")
        elif kind == "style":
            assert f'name="{name}"' in (ANDROID / "app/src/main/res/values/themes.xml").read_text(encoding="utf-8")


def test_version_catalog_parses_and_is_consistent():
    cat = tomllib.loads((ANDROID / "gradle/libs.versions.toml").read_text(encoding="utf-8"))
    assert {"agp", "kotlin", "composeBom"} <= set(cat["versions"])
    gradle = gradle_text()
    for alias in re.findall(r"libs\.([\w.]+)", gradle):
        parts = alias.split(".")
        if parts[0] == "plugins":
            assert "-".join(parts[1:]) in cat["plugins"], alias
        else:
            assert "-".join(parts) in cat["libraries"], alias


def test_tagline_matches_between_platforms():
    from netbridge.ui.app import TAGLINE

    kt = (ANDROID / "app/src/main/java/org/netbridge/app/Branding.kt").read_text(encoding="utf-8")
    assert f'"{TAGLINE}"' in kt
    assert TAGLINE in (ANDROID / "app/src/main/res/values/strings.xml").read_text(encoding="utf-8")


def test_wrapper_points_at_gradle_matching_agp():
    props = (ANDROID / "gradle/wrapper/gradle-wrapper.properties").read_text(encoding="utf-8")
    assert "gradle-8.13-bin.zip" in props
    cat = tomllib.loads((ANDROID / "gradle/libs.versions.toml").read_text(encoding="utf-8"))
    assert cat["versions"]["agp"].startswith("8.13")
