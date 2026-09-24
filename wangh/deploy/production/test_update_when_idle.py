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

    def test_conversation_idle_allows_browsing_users(self):
        snapshot = {**self.snapshot(), 'recent_users': 10}
        self.assertFalse(release.idle(snapshot))
        self.assertTrue(release.idle(snapshot, conversations_only=True))

    def test_conversation_idle_still_requires_complete_runtime_checks(self):
        snapshot = {**self.snapshot(), 'recent_users': 10}
        for key in ('active_runs', 'unfinished_jobs'):
            for value in (1, None, False):
                self.assertFalse(release.idle({**snapshot, key: value}, conversations_only=True))
            missing = dict(snapshot)
            del missing[key]
            self.assertFalse(release.idle(missing, conversations_only=True))
        for workers in ([], [0, 0, 0], [0, 0, 0, None], [0, 0, 0, False], [0, 0, 1, 0]):
            self.assertFalse(release.idle({**snapshot, 'workers': workers}, conversations_only=True))


if __name__ == '__main__':
    unittest.main()
