import importlib.util
import unittest
from pathlib import Path

spec = importlib.util.spec_from_file_location('idle_release', Path(__file__).with_name('update-when-idle.py'))
release = importlib.util.module_from_spec(spec)
spec.loader.exec_module(release)


class IdleReleaseTests(unittest.TestCase):
    def snapshot(self):
        return {'recent_users': 0, 'active_runs': 0, 'unfinished_jobs': 0, 'workers': [0, 0, 0, 0]}

    def test_all_checks_are_required(self):
        self.assertTrue(release.idle(self.snapshot()))
        for key in self.snapshot():
            value = self.snapshot()
            del value[key]
            self.assertFalse(release.idle(value))

    def test_any_activity_blocks_deployment(self):
        for key in ('recent_users', 'active_runs', 'unfinished_jobs'):
            value = self.snapshot()
            value[key] = 1
            self.assertFalse(release.idle(value))
        for worker in range(4):
            value = self.snapshot()
            value['workers'][worker] = 1
            self.assertFalse(release.idle(value))

    def test_missing_or_invalid_worker_responses_are_not_idle(self):
        for workers in ([], [0, 0, 0], [0, 0, 0, None], [0, 0, 0, False]):
            self.assertFalse(release.idle({**self.snapshot(), 'workers': workers}))


if __name__ == '__main__':
    unittest.main()
