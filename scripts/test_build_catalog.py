import hashlib
import json
import plistlib
import struct
import tempfile
import unittest
import zipfile
import zlib
from datetime import datetime
from pathlib import Path

import build_catalog as bc


def cgbi(rgba):
    def chunk(k, b):
        return struct.pack(">I", len(b)) + k + b + struct.pack(">I", zlib.crc32(k + b))
    r, g, b, a = rgba
    c = zlib.compressobj(9, zlib.DEFLATED, -15)
    idat = c.compress(bytes([0, b, g, r, a])) + c.flush()
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"CgBI", b"\0\0\0\0")
            + chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 6, 0, 0, 0)) + chunk(b"IDAT", idat) + chunk(b"IEND", b""))


def ipa(path, bundle="com.example.demo", version="1.0", profile=None, icon=None):
    path.parent.mkdir(parents=True, exist_ok=True)
    root = "Payload/Demo.app/"
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr(root + "Info.plist", plistlib.dumps({
            "CFBundleIdentifier": bundle, "CFBundleShortVersionString": version, "CFBundleName": "Demo <1>",
            "MinimumOSVersion": "17.0",
            "CFBundleIcons": {"CFBundlePrimaryIcon": {"CFBundleIconFiles": ["AppIcon60x60"]}}}, fmt=plistlib.FMT_BINARY))
        if profile:
            z.writestr(root + "embedded.mobileprovision", b"\x30\x82" + plistlib.dumps(profile) + b"\0")
            z.writestr(root + "_CodeSignature/CodeResources", "x")
        if icon:
            z.writestr(root + "AppIcon60x60@2x.png", icon)
    return path


AD_HOC = {"ProvisionedDevices": ["1"], "ExpirationDate": datetime(2099, 1, 1)}


class CatalogTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.builder = bc.Builder(self.root, "o/r", "main")
        self.builder.releases = lambda: []

    def test_folder_ipa(self):
        path = ipa(self.root / "apps/demo/De mo.ipa", profile=AD_HOC, icon=cgbi((1, 2, 3, 255)))
        ipa(self.root / "apps/demo/new.ipa", version="1.10")
        ipa(self.root / "apps/demo/old.ipa", version="1.9")
        ipa(self.root / "apps/ota.ipa", bundle="com.example.ota", profile=AD_HOC)
        (self.root / "apps/broken.ipa").write_text("x")
        (self.root / "manifests").mkdir()
        (self.root / "manifests/gone.plist").write_text("x")
        self.builder.build()
        apps = {a["id"]: a for a in json.loads((self.root / "catalog.json").read_text())["apps"]}
        self.assertEqual(set(apps), {"com.example.demo", "com.example.ota"})
        self.assertEqual(apps["com.example.demo"]["version"], "1.10")
        self.assertIsNone(apps["com.example.demo"]["manifestURL"])
        self.assertEqual(len(self.builder.failed), 1)
        self.assertEqual([p.name for p in (self.root / "manifests").iterdir()], ["com.example.ota.plist"])
        page = (self.root / "index.html").read_text()
        self.assertIn("Demo &lt;1&gt;", page)
        self.assertIn("itms-services://", page)
        self.assertTrue(path.exists())

    def test_release_ipa_metadata_and_icon(self):
        src = ipa(self.root / "src.ipa", icon=cgbi((1, 2, 3, 255)))
        self.builder.releases = lambda: [
            {"draft": True, "assets": [{"name": "x.ipa"}]},
            {"draft": False, "body": "説明\n", "assets": [
                {"id": 1, "name": "Demo.ipa", "url": "api", "browser_download_url": "https://github.com/o/r/releases/download/v1/Demo.ipa",
                 "updated_at": "2026-12-24T00:00:00Z"}, {"id": 2, "name": "notes.txt"}]}]
        self.builder.open = lambda url, accept: open(src, "rb")
        (self.root / "apps/com.example.demo").mkdir(parents=True)
        (self.root / "apps/com.example.demo/app.json").write_text('{"name": "デモ"}')
        app, = self.builder.build()
        self.assertEqual((app["name"], app["description"]), ("デモ", "説明"))
        self.assertEqual(app["sha256"], hashlib.sha256(src.read_bytes()).hexdigest())
        self.assertEqual(app["fileSize"], src.stat().st_size)
        self.assertEqual(app["iconURL"], "https://raw.githubusercontent.com/o/r/main/icons/com.example.demo.auto.png")
        png = (self.root / "icons/com.example.demo.auto.png").read_bytes()
        i = png.index(b"IDAT")
        size = struct.unpack(">I", png[i - 4:i])[0]
        self.assertEqual(zlib.decompress(png[i + 4:i + 4 + size]), bytes([0, 1, 2, 3, 255]))

    def test_expired_profile_is_not_ota(self):
        ipa(self.root / "apps/a.ipa", profile={**AD_HOC, "ExpirationDate": datetime(2020, 1, 1)})
        self.assertIsNone(self.builder.build()[0]["manifestURL"])


if __name__ == "__main__":
    unittest.main()
