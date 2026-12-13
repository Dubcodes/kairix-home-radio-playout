import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from operational import Settings, defaults_from_config
from test_radio import Clock


class SettingsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name)/'Data/settings.json'
        self.clock = Clock()
        self.settings = Settings({'volume': 60}, self.path, clock=self.clock)

    def test_atomic_validation_precedence_and_unknown_keys(self):
        s = self.settings
        self.assertEqual(s.values['volume'], 60)
        with self.assertRaises(ValueError): s.update({'music_min': 5})
        self.assertEqual(s.values['music_min'], 1)
        s.update({'music_min': 5, 'music_max': 8})
        self.assertEqual(s.values['music_min'], 5)
        for change in ({'volume': -1}, {'volume': True}, {'volume': 10.5},
                       {'music_enabled': 'OFF'}, {'fade_seconds': float('nan')},
                       {'required_target_seconds': 4000}, {'password': 'no'}):
            with self.subTest(change=change), self.assertRaises(ValueError): s.update(change)
        s.flush(force=True)
        restored = Settings({'volume': 70}, self.path)
        self.assertEqual(restored.values['music_min'], 5)
        self.assertEqual(restored.values['volume'], 70)

    def test_debounce_no_ticks_or_unchanged_writes_and_shutdown_flush(self):
        s = self.settings
        with patch('operational.atomic_json') as write:
            for _ in range(100): s.flush()
            write.assert_not_called()
            s.update({'volume': 50})
            self.clock.t += 4
            s.flush()
            s.update({'volume': 40})
            self.clock.t += 4
            s.flush()
            write.assert_not_called()
            self.clock.t += 1
            s.flush()
            self.assertEqual(write.call_count, 1)
            for _ in range(100):
                s.update({'volume': 40})
                self.clock.t += 10
                s.flush()
            self.assertEqual(write.call_count, 1)
            s.update({'volume': 30})
            s.flush(force=True)
            self.assertEqual(write.call_count, 2)

    def test_legacy_migration_and_current_settings_win(self):
        legacy = self.path.parent.parent/'radio-recovery.json'
        original = json.dumps({'enabled': True, 'auto_shows': False, 'volume': 30})
        legacy.write_text(original)
        s = Settings({}, self.path, clock=self.clock, legacy=legacy)
        self.assertTrue(s.values['enabled'])
        self.assertEqual(s.values['volume'], 30)
        s.flush(force=True)
        legacy.write_text('{"volume": 99}')
        self.assertEqual(Settings({}, self.path, legacy=legacy).values['volume'], 30)

    def test_corrupt_primary_uses_backup_and_preserves_unknown_fields(self):
        self.path.parent.mkdir()
        document = {'schema_version': 1, 'future': 'kept', 'overrides': {'volume': 44, 'future_setting': {'a': 1}}}
        self.path.with_name('settings.json.bak').write_text(json.dumps(document))
        self.path.write_text('{"overrides":')
        s = Settings({}, self.path, clock=self.clock)
        self.assertEqual(s.values['volume'], 44)
        self.assertTrue(s.error)
        s.update({'volume': 45})
        s.flush(force=True)
        saved = json.loads(self.path.read_text())
        self.assertEqual(saved['future'], 'kept')
        self.assertEqual(saved['overrides']['future_setting'], {'a': 1})
        self.assertEqual(self.path.with_name('settings.json.corrupt').read_text(), '{"overrides":')

    def test_corrupt_no_backup_and_invalid_pair_fall_back_safely(self):
        self.path.parent.mkdir()
        for raw in ('null', '{}', '{"schema_version":1,"overrides":{"music_min":9}}',
                    '{"schema_version":true,"overrides":{}}',
                    '{"schema_version":1,"overrides":{},"future":NaN}',
                    '[' * 1200 + '0' + ']' * 1200):
            self.path.write_text(raw)
            s = Settings({'volume': 55}, self.path)
            self.assertEqual(s.values['volume'], 55)
            self.assertEqual(s.values['music_min'], 1)
            self.assertTrue(s.error)

    def test_write_failure_retry_is_bounded_and_keeps_pending(self):
        self.settings.update({'volume': 40})
        self.clock.t += 5
        with patch('operational.atomic_json', side_effect=OSError('disk full')) as write:
            for _ in range(100): self.settings.flush()
            self.assertEqual(write.call_count, 1)
            self.assertTrue(self.settings.error)
        self.clock.t += 5
        self.settings.flush()
        self.assertEqual(Settings({}, self.path).values['volume'], 40)

    def test_reset_retains_unknown_fields_and_removes_overrides(self):
        self.settings.update({'volume': 20})
        self.settings.flush(force=True)
        self.settings.document['overrides']['future'] = 123
        self.settings.reset()
        self.settings.flush(force=True)
        self.assertEqual(self.settings.values['volume'], 60)
        self.assertEqual(json.loads(self.path.read_text())['overrides'], {'future': 123})

    def test_install_operational_defaults_override_legacy_defaults(self):
        values = defaults_from_config({'volume': 60, 'music_per_cycle': [2, 3], 'operational_defaults': {'volume': 80}})
        self.assertEqual(values['volume'], 80)
        self.assertEqual(values['music_min'], 2)


if __name__ == '__main__': unittest.main()
