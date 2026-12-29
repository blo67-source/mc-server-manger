import importlib.util
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

spec = importlib.util.spec_from_file_location('fleet_tools', Path(__file__).resolve().parents[1] / 'scripts/mc-fleet-tools-ui.py')
tools = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tools)


class FleetToolsTests(unittest.TestCase):
    def test_utc_rollover_and_validation(self):
        now = datetime(2026, 1, 2, 23, 59, tzinfo=timezone.utc)
        self.assertEqual(tools.next_due('00:00', now), int(datetime(2026, 1, 3, tzinfo=timezone.utc).timestamp()))
        for invalid in (None, '24:00', '1:00', '00:60'):
            with self.assertRaises(ValueError):
                tools.next_due(invalid, now)

    def test_due_backup_is_claimed_once_and_result_persists(self):
        with tempfile.TemporaryDirectory() as directory:
            db = Path(directory) / 'schedules.json'
            now = datetime(2026, 1, 2, 4, 0, tzinfo=timezone.utc)
            with patch.object(tools, 'SCHEDULES', db), patch.object(tools.ui.fleet, 'server_names', return_value=['alpha']), patch.object(tools.ui, 'run_action', return_value=(1, 'failed')) as run:
                tools.ui.accounts.save(db, {'alpha': {'time': '04:00', 'due': int(now.timestamp()), 'last': None}})
                self.assertTrue(tools.run_schedule(now))
                self.assertFalse(tools.run_schedule(now))
                run.assert_called_once_with('alpha', 'backup')
                self.assertEqual(tools.ui.accounts.load(db)['alpha']['last']['state'], 'failed (exit 1)')
                tools.change_schedule('alpha', '')
                self.assertEqual(tools.ui.accounts.load(db), {})

    def test_player_arguments_are_restricted(self):
        self.assertEqual(tools.player_args('allow', 'Alex_123'), ('whitelist', 'add', 'Alex_123'))
        for operation, name in [('op', 'Alex;stop'), ('kick', None), ('exec', 'Alex'), ([], 'Alex')]:
            with self.assertRaises(ValueError):
                tools.player_args(operation, name)
