import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts/video.mjs"
RUNTIME_AVAILABLE = all(shutil.which(name) for name in ("node", "agent-browser", "ffmpeg", "ffprobe"))


class VideoProductionTests(unittest.TestCase):
    def run_video(self, *arguments):
        return subprocess.run(["node", str(SCRIPT), *map(str, arguments)], capture_output=True, text=True, timeout=180)

    def test_imported_resources_match_recorded_sources(self):
        manifest = json.loads((ROOT / "UPSTREAM.json").read_text())
        for entry in manifest["implementation"]["files"]:
            self.assertEqual(hashlib.sha256((ROOT / entry["local"]).read_bytes()).hexdigest(), entry["sha256"])
        self.assertEqual(hashlib.sha256((ROOT / "reference/video-skills.json").read_bytes()).hexdigest(), manifest["catalog"]["sha256"])

    @unittest.skipUnless(shutil.which("node"), "Node is required")
    def test_initialization_preserves_existing_project(self):
        with tempfile.TemporaryDirectory() as directory:
            project = Path(directory) / "project"
            self.assertEqual(self.run_video("init", project).returncode, 0)
            source = project / "index.html"
            source.write_text("existing user project")
            self.assertNotEqual(self.run_video("init", project).returncode, 0)
            self.assertEqual(source.read_text(), "existing user project")

    @unittest.skipUnless(RUNTIME_AVAILABLE, "Executor browser and media tools are required")
    def test_vertical_mp4_has_exact_frames_and_padded_audio_and_preserves_outputs(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            project = base / "project"
            self.assertEqual(self.run_video("init", project).returncode, 0)
            source = project / "index.html"
            text = source.read_text().replace("len:2*BAR", "len:BAR").replace("'FRAMEWRIGHT'", "'科研 Research'")
            source.write_text(text)
            before = source.read_bytes()
            audio = base / "short.wav"
            subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=frequency=440:duration=1", str(audio)], check=True)
            delivery = base / "delivery"
            result = self.run_video("render", source, delivery, "--width", "160", "--aspect", "9:16", "--audio", audio)
            self.assertEqual(result.returncode, 0, result.stderr)
            report = json.loads((delivery / "report.json").read_text())
            self.assertTrue(report["determinism"]["passed"])
            self.assertEqual(report["coverFrame"], 30)
            video = next(stream for stream in report["measured"]["streams"] if stream["codec_type"] == "video")
            audio_stream = next(stream for stream in report["measured"]["streams"] if stream["codec_type"] == "audio")
            self.assertEqual((video["width"], video["height"], int(video["nb_read_frames"])), (160, 284, 60))
            self.assertAlmostEqual(float(audio_stream["duration"]), 2.0, delta=0.05)
            self.assertEqual(source.read_bytes(), before)
            output_before = (delivery / "video.mp4").read_bytes()
            self.assertNotEqual(self.run_video("render", source, delivery, "--width", "160").returncode, 0)
            self.assertEqual((delivery / "video.mp4").read_bytes(), output_before)
            self.assertTrue((delivery / "encoded-frame.png").is_file())

    @unittest.skipUnless(RUNTIME_AVAILABLE, "Executor browser and media tools are required")
    def test_render_rejects_frames_that_depend_on_render_order(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            source = base / "nondeterministic.html"
            source.write_text((ROOT / "assets/skeleton.html").read_text().replace("S.post.grain=6;", "S.post.grain=6; window.renderCount=(window.renderCount||0)+1; S.g.fillStyle=window.renderCount%2?'red':'blue'; S.g.fillRect(0,0,500,500);"))
            result = self.run_video("render", source, base / "output", "--width", "160")
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("changes when rendered in reverse order", result.stderr)
            self.assertFalse((base / "output/video.mp4").exists())


if __name__ == "__main__":
    unittest.main()
