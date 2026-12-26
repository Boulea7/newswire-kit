from datetime import timedelta
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from counter import vision


REGIONS = {name: [0, i / 4, 1, .24]
           for i, name in enumerate(("selection", "stock", "top", "button"))}


class TestVision(unittest.TestCase):
    def test_price(self):
        self.assertEqual(vision.fen("￥1499.01"), 149901)
        self.assertEqual(vision.fen("0.1元"), 10)
        for text in ("19", "19元起", "¥10-19", "¥19 ¥12", "订金19元",
                     "0元", "¥19.012", "¥1 2", "1O元", "¥1,2", None):
            self.assertIsNone(vision.fen(text))

    def test_regions(self):
        self.assertEqual(vision.regions(REGIONS), REGIONS)
        for box in ([0, 0, .1, .1], [-1, 0, 1, 1], [True, 0, 0, 1],
                    [0, 0, float("nan"), .1], [0, 0, .1, 1.1]):
            with self.assertRaises(ValueError):
                vision.regions({**REGIONS, "stock": box})

    def test_stability(self):
        times = [vision.instant(t) for t in
                 ("2026-12-01T10:00:00+08:00", "2026-12-01T02:00:00.800Z")]
        a = dict(selection="黑色16GB", stock="有货", top="￥1499.01", button="1499.01元")
        row = vision.witness("jd", times, [a, a])
        self.assertEqual(set(row), {"v", "via", "platform", "samples", "observed_at", "evidence"})
        self.assertRegex(row["evidence"], r"^v-[0-9a-f]{24}$")
        self.assertEqual(row["observed_at"], row["samples"][1]["at"])
        self.assertEqual(row["samples"][0]["top_fen"], 149901)
        for change in (dict(selection="蓝色16GB"), dict(stock="售罄"), dict(stock="立即购买"),
                       dict(button="1599.01元"), dict(top="¥99 ¥19"), dict(selection="请登录"),
                       dict(selection="请验证"), dict(selection="https://example.invalid"),
                       dict(selection="138 0000 0000"), dict(selection="A" * 81)):
            changed = vision.witness("jd", times, [a, dict(a, **change)])
            for sample in changed["samples"]:
                self.assertIsNone(sample["button_fen"])
                self.assertIsNone(sample["top_fen"])
        for t in ("2026-01-01T10:11:01", "2026-02-30T10:11:01Z", "bad"):
            with self.assertRaises(ValueError):
                vision.instant(t)
        for delta in (0, -1, .799999, 30.000001):
            with self.assertRaises(ValueError):
                vision.gap([times[0], times[0] + timedelta(seconds=delta)])

    def test_reject_untrusted_or_duplicate(self):
        with TemporaryDirectory() as folder:
            base = Path(folder)
            for path in ("https://example.invalid", "/dev/null", "../outside", "file:x", "a/b"):
                with self.assertRaises(ValueError):
                    vision.media_path(base, path)
            (base/"frame").write_bytes(vision.PNG)
            (base/"link").symlink_to(base/"frame")
            with self.assertRaises(ValueError):
                vision.image(base/"link")
            job = dict(images=["frame", "frame"], platform="jd",
                       times=["2026-12-01T10:00:00Z", "2026-12-01T10:00:01Z"])
            with self.assertRaises(ValueError):
                vision.observe(job, base, self.fail)
            for marks in ([-1, 900], [500, 500], [False, 900], [0, 30001], [0, 799]):
                with self.assertRaises(ValueError):
                    vision.video(base/"frame", marks)

    @unittest.skipUnless(os.environ.get("VISION_SMOKE") == "1", "opt-in local macOS test")
    def test_local_vision(self):
        with TemporaryDirectory() as folder:
            base = Path(folder)
            subprocess.run(["nice", "-n", "19", "/usr/bin/swift", "-"], cwd=base,
                           input=RENDER, text=True, check=True, timeout=90)
            jobs = [dict(platform="jd", images=[f"{i}-0.png", f"{i}-1.png"],
                         times=["2026-12-01T10:00:00Z", "2026-12-01T10:00:01Z"])
                    for i in range(3)]
            if shutil.which("ffmpeg"):
                subprocess.run(["nice", "-n", "19", "ffmpeg", "-v", "error",
                                "-filter_threads", "1", "-threads", "1", "-loop", "1",
                                "-framerate", "5", "-i", "1-0.png", "-t", "1.6", "-c:v",
                                "png", "-threads", "1", "clip.mov"], cwd=base, check=True)
                jobs.append(dict(platform="jd", video="clip.mov",
                                 start="2026-12-01T10:00:00Z", pts_ms=[0, 1000]))
            (base/"jobs").write_text("\n".join(map(json.dumps, jobs)))
            (base/"regions").write_text(json.dumps({k: [0, i/4, 1, .25]
                                                    for i, k in enumerate(vision.NAMES)}))
            cmd = [sys.executable, "-B", "-m", "counter.vision", "--jobs", str(base/"jobs"),
                   "--regions", str(base/"regions")]
            run = subprocess.run(cmd, capture_output=True, text=True, timeout=180)
            self.assertEqual(run.returncode, 0, run.stderr)
            rows = list(map(json.loads, run.stdout.splitlines()))
            self.assertEqual(len(rows), len(jobs))
            for i, row in enumerate(rows):
                for sample in row["samples"]:
                    self.assertEqual(sample["selection"], "黑色16GB" if i else "黑色标准装")
                    self.assertEqual(sample["stock"], "in_stock")
                    for key in ("top_fen", "button_fen"):
                        self.assertEqual(sample[key], None if i == 2 else 149901)
            if len(jobs) == 4:
                self.assertEqual(json.loads(run.stderr.splitlines()[-1])["frames"], [0, 5])


# Generate six small synthetic price tags in memory. No desktop capture or private input.
RENDER = r"""
import AppKit
for i in 0...2 {
    for j in 0...1 {
        let rep = NSBitmapImageRep(bitmapDataPlanes: nil, pixelsWide: 640, pixelsHigh: 400,
                                   bitsPerSample: 8, samplesPerPixel: 4, hasAlpha: true,
                                   isPlanar: false, colorSpaceName: .deviceRGB,
                                   bytesPerRow: 0, bitsPerPixel: 0)!
        NSGraphicsContext.current = NSGraphicsContext(bitmapImageRep: rep)!
        NSColor.white.setFill()
        NSRect(x: 0, y: 0, width: 640, height: 400).fill()
        let attributes: [NSAttributedString.Key: Any] = [
            .font: NSFont(name: "STHeitiSC-Medium", size: 56)!,
            .foregroundColor: NSColor.black
        ]
        let lines = [i == 0 ? "黑色标准装" : "黑色16GB", "有货",
                     "1499.01元", i == 2 ? "1599.01元" : "1499.01元"]
        for (n, line) in lines.enumerated() {
            let size = line.size(withAttributes: attributes)
            line.draw(at: NSPoint(x: 320-size.width/2, y: CGFloat(350-n*100)-size.height/2),
                      withAttributes: attributes)
        }
        NSColor.gray.setFill()
        NSRect(x: j, y: 0, width: 1, height: 1).fill()
        NSGraphicsContext.current = nil
        try rep.representation(using: .png, properties: [:])!.write(
            to: URL(fileURLWithPath: "\(i)-\(j).png"))
    }
}
"""
