#!/usr/bin/env python3
"""ReleasesとappsフォルダのIPAから、catalog.json・アイコン・OTA用manifestを生成する。標準ライブラリのみ使用。"""
import hashlib
import html
import json
import os
import plistlib
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import urllib.parse
import urllib.request
import zipfile
import zlib
from datetime import datetime, timezone
from pathlib import Path

SAFE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._+-]{0,199}")


def version_key(v):
    nums = [int(m.group()) if (m := re.match(r"\d+", p)) else 0 for p in v.split(".")]
    while nums and nums[-1] == 0:
        nums.pop()
    return nums


def normalize_png(data):
    """Xcodeが変換したCgBI形式のPNGを、通常のPNGに戻す(8bit RGBA・非インターレースのみ)。"""
    if data[12:16] != b"CgBI":
        return data
    pos, chunks, idat = 8, [], b""
    while pos + 8 <= len(data):
        size, kind = struct.unpack(">I4s", data[pos:pos + 8])
        body = data[pos + 8:pos + 8 + size]
        pos += 12 + size
        if kind == b"IDAT":
            idat += body
        elif kind != b"CgBI":
            chunks.append((kind, body))
    width, height, depth, color, _, _, interlace = struct.unpack(">IIBBBBB", dict(chunks)[b"IHDR"])
    if (depth, color, interlace) != (8, 6, 0):
        return None
    raw = bytearray(zlib.decompress(idat, -15))
    stride = width * 4 + 1
    # PNGのフィルタは同じチャンネル同士で計算されるので、フィルタ済みのままBとRを入れ替えられる。
    for y in range(height):
        a = y * stride + 1
        b = a + width * 4
        raw[a:b:4], raw[a + 2:b:4] = raw[a + 2:b:4], raw[a:b:4]
    out = [(k, b) for k, b in chunks if k == b"IHDR"] + [(b"IDAT", zlib.compress(bytes(raw), 9)), (b"IEND", b"")]
    return b"\x89PNG\r\n\x1a\n" + b"".join(
        struct.pack(">I", len(b)) + k + b + struct.pack(">I", zlib.crc32(k + b)) for k, b in out)


def inspect(ipa):
    """IPAのメタデータ、アイコン、OTA可否を返す。"""
    with zipfile.ZipFile(ipa) as z:
        names = z.namelist()
        plists = [n for n in names if re.fullmatch(r"Payload/[^/]+\.app/Info\.plist", n)]
        if len(plists) != 1:
            raise ValueError("Payload内にアプリが1つ必要です")
        root = plists[0][:-len("Info.plist")]
        info = plistlib.loads(z.read(plists[0]))

        icons = info.get("CFBundleIcons", {}).get("CFBundlePrimaryIcon", {}).get("CFBundleIconFiles", [])
        found = [n for n in names if n.endswith(".png") and "/" not in n[len(root):]
                 and any(n[len(root):].startswith(i) for i in icons)]
        icon = normalize_png(z.read(max(found, key=lambda n: z.getinfo(n).file_size))) if found else None

        ota = False
        if root + "embedded.mobileprovision" in names and root + "_CodeSignature/CodeResources" in names:
            cms = z.read(root + "embedded.mobileprovision")
            if m := re.search(rb"<\?xml.*?</plist>", cms, re.S):
                p = plistlib.loads(m.group())
                now = datetime.now(timezone.utc).replace(tzinfo=None)
                ota = (bool(p.get("ProvisionsAllDevices")) or "ProvisionedDevices" in p) and p["ExpirationDate"] > now
    return {
        "bundleIdentifier": info["CFBundleIdentifier"],
        "version": info.get("CFBundleShortVersionString") or info["CFBundleVersion"],
        "name": info.get("CFBundleDisplayName") or info.get("CFBundleName") or info["CFBundleIdentifier"],
        "minimumIOSVersion": info.get("MinimumOSVersion", "0"),
    }, icon, ota


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(1 << 20):
            h.update(chunk)
    return h.hexdigest()


class Builder:
    def __init__(self, root, repository, branch, token=None):
        self.root, self.token = Path(root), token
        self.api = f"https://api.github.com/repos/{repository}"
        self.raw = f"https://raw.githubusercontent.com/{repository}/{urllib.parse.quote(branch)}"
        self.failed = []

    def open(self, url, accept):
        headers = {"Accept": accept, "User-Agent": "nexora-catalog"}
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        request = urllib.request.Request(url)
        for k, v in headers.items():
            # リダイレクト先(ストレージ)にはトークンを送らない。
            request.add_unredirected_header(k, v)
        return urllib.request.urlopen(request, timeout=60)

    def releases(self):
        page = 1
        while True:
            with self.open(f"{self.api}/releases?per_page=100&page={page}", "application/vnd.github+json") as r:
                batch = json.load(r)
            yield from batch
            if len(batch) < 100:
                return
            page += 1

    def sources(self, tmp):
        """(表示名, IPAのパスを返す関数, ダウンロードURL, 更新日時, 説明) を列挙する。"""
        for release in self.releases():
            if release["draft"]:
                continue
            for asset in release["assets"]:
                if not asset["name"].lower().endswith(".ipa"):
                    continue

                def fetch(asset=asset):
                    path = Path(tmp) / f"{asset['id']}.ipa"
                    with self.open(asset["url"], "application/octet-stream") as r, open(path, "wb") as f:
                        shutil.copyfileobj(r, f)
                    return path
                yield asset["name"], fetch, asset["browser_download_url"], asset["updated_at"], release.get("body") or ""
        for path in sorted((self.root / "apps").rglob("*.ipa")):
            rel = path.relative_to(self.root).as_posix()
            date = subprocess.run(["git", "log", "-1", "--format=%cI", "--", rel], cwd=self.root,
                                  capture_output=True, text=True).stdout.strip()
            yield rel, (lambda path=path: path), f"{self.raw}/{urllib.parse.quote(rel)}", \
                date or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), ""

    def build(self):
        latest = {}
        with tempfile.TemporaryDirectory() as tmp:
            for label, fetch, url, updated, notes in self.sources(tmp):
                try:
                    path = fetch()
                    meta, icon, ota = inspect(path)
                    if not (SAFE.fullmatch(meta["bundleIdentifier"]) and SAFE.fullmatch(meta["version"])):
                        raise ValueError("Bundle IDまたはバージョンに使えない文字があります")
                    app = {
                        "id": meta["bundleIdentifier"], **meta, "description": notes.strip(), "iconURL": None,
                        "downloadURL": url, "sha256": sha256(path), "fileSize": path.stat().st_size,
                        "updatedAt": updated, "manifestURL": None,
                    }
                    if path.parent == Path(tmp):
                        path.unlink()
                except (OSError, ValueError, KeyError, zipfile.BadZipFile, plistlib.InvalidFileException) as e:
                    # 1件の不備で他のアプリの更新を止めない。最後に失敗として報告する。
                    self.failed.append(f"{label}: {e}")
                    continue
                key = (version_key(app["version"]), datetime.fromisoformat(updated.replace("Z", "+00:00")))
                if app["id"] not in latest or key > latest[app["id"]][0]:
                    latest[app["id"]] = (key, app, icon, ota)

        manifests = self.root / "manifests"
        manifests.mkdir(exist_ok=True)
        (self.root / "icons").mkdir(exist_ok=True)
        apps = []
        for _, app, icon, ota in latest.values():
            self.finish(app, icon, ota)
            apps.append(app)
        apps.sort(key=lambda a: (a["name"].lower(), a["id"]))
        keep = {f"{a['id']}.plist" for a in apps if a["manifestURL"]}
        for old in manifests.glob("*.plist"):
            if old.name not in keep:
                old.unlink()
        (self.root / "catalog.json").write_text(
            json.dumps({"schemaVersion": 1, "apps": apps}, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        (self.root / "index.html").write_text(self.page(apps), encoding="utf-8")
        return apps

    def finish(self, app, icon, ota):
        override = self.root / "apps" / app["id"] / "app.json"
        if override.exists():
            data = json.loads(override.read_text(encoding="utf-8"))
            app.update({k: data[k] for k in ("name", "description") if k in data})
        # 手動で置いた icons/<Bundle ID>.png を優先する。自動抽出分は .auto.png とする。
        manual, auto = (self.root / "icons" / f"{app['id']}{s}" for s in (".png", ".auto.png"))
        if icon:
            auto.write_bytes(icon)
        chosen = manual if manual.exists() else auto if icon else None
        if chosen:
            app["iconURL"] = f"{self.raw}/icons/{chosen.name}"
        if ota:
            manifest = {"items": [{
                "assets": [{"kind": "software-package", "url": app["downloadURL"]}],
                "metadata": {"bundle-identifier": app["bundleIdentifier"], "bundle-version": app["version"],
                             "kind": "software", "title": app["name"]},
            }]}
            (self.root / "manifests" / f"{app['id']}.plist").write_bytes(plistlib.dumps(manifest))
            app["manifestURL"] = f"{self.raw}/manifests/{app['id']}.plist"

    @staticmethod
    def page(apps):
        """GitHub Pagesを有効にすると、Safariからもインストールできるページ。"""
        rows = "".join(
            f'<li><b>{html.escape(a["name"])}</b> {html.escape(a["version"])} '
            f'<a href="itms-services://?action=download-manifest&amp;url={urllib.parse.quote(a["manifestURL"], safe="")}">'
            "インストール</a></li>" for a in apps if a["manifestURL"])
        return ('<!doctype html><html lang="ja"><meta charset="utf-8">'
                '<meta name="viewport" content="width=device-width"><title>NEXORA</title>'
                "<style>body{font:17px/1.6 -apple-system,sans-serif;max-width:40rem;margin:2rem auto;padding:0 1rem}"
                "li{margin:1rem 0}</style><h1>NEXORA</h1>"
                + (f"<ul>{rows}</ul>" if rows else "<p>Safariからインストールできるアプリはありません。</p>") + "</html>\n")


if __name__ == "__main__":
    builder = Builder(Path(__file__).resolve().parent.parent, os.environ["GITHUB_REPOSITORY"],
                      os.environ.get("BRANCH", "main"), os.environ.get("GITHUB_TOKEN"))
    print(f"{len(builder.build())}件のアプリを登録しました")
    for f in builder.failed:
        print(f"::warning::読み取れないIPAを除外しました: {f}", file=sys.stderr)
