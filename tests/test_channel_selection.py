import contextlib
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import batch
import discord_note as app


class ChannelSelectionTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        for module in (app, batch):
            patcher = patch.object(module, 'ROOT', root)
            patcher.start()
            self.addCleanup(patcher.stop)
        environment = patch.dict(os.environ, {
            'ARCHIVE_PASSWORD': 'synthetic-archive-password-long-enough',
            'DISCORD_BOT_TOKEN': 'synthetic-bot-token',
            'DISCORD_CHANNEL_CONFIG': json.dumps({'guild_id': '1', 'channel_ids': ['2', '3']}),
        }, clear=True)
        environment.start()
        self.addCleanup(environment.stop)
        (root / 'requests').mkdir()
        self.request_path = root / 'requests' / 'collect.json'

    def request_file(self, value):
        self.request_path.write_text(json.dumps(value))

    def run_batch(self):
        observed = []

        def observe_config(**kwargs):
            observed.append((app.config(), kwargs))
            return {'channels': [], 'coverage': {}}

        def observe_read(**kwargs):
            observed.append((app.config(), kwargs))
            return []

        with patch.object(batch, 'sync', side_effect=observe_config), \
                patch.object(batch, 'read_messages', side_effect=observe_read), \
                contextlib.redirect_stdout(io.StringIO()):
            batch.main()
        return observed

    def test_subset_applies_to_both_sync_and_read_with_date_range(self):
        self.request_file({'channel_ids': ['3'], 'start_date': '2026-11-01', 'end_date': '2026-11-03'})
        observed = self.run_batch()
        self.assertEqual([entry[0]['channel_ids'] for entry in observed], [['3'], ['3']])
        self.assertEqual(observed[0][0]['guild_id'], '1')
        self.assertEqual(observed[0][1]['max_pages'], 100)
        self.assertIsNone(observed[1][1]['limit'])
        self.assertEqual((observed[0][1]['until'] - observed[0][1]['since']).days, 3)

    def test_subset_without_date_keeps_existing_recent_limits(self):
        self.request_file({'channel_ids': ['2']})
        observed = self.run_batch()
        self.assertEqual(observed[0][1], {'max_pages': 5})
        self.assertEqual(observed[1][1], {'limit': 1000})
        self.assertEqual(observed[1][0]['channel_ids'], ['2'])

    def test_omitted_subset_keeps_complete_configured_allowlist(self):
        self.request_file({'requested_at': '2026-12-02T00:00:00Z'})
        observed = self.run_batch()
        self.assertEqual([entry[0]['channel_ids'] for entry in observed], [['2', '3'], ['2', '3']])

    def test_invalid_subset_fails_before_sync_or_read(self):
        for value in [[], None, '2', {}, [2], [True], ['99'], ['2', '99'], ['２'], ['2', '2']]:
            self.request_file({'channel_ids': value})
            with self.subTest(value=value), \
                    patch.object(batch, 'sync') as sync, \
                    patch.object(batch, 'read_messages') as read, \
                    self.assertRaises(ValueError):
                try:
                    batch.main()
                finally:
                    sync.assert_not_called()
                    read.assert_not_called()

    def test_schedule_ignores_valid_subset_and_retained_date(self):
        self.request_file({'channel_ids': ['3'], 'target_date': '2026-11-01'})
        os.environ['GITHUB_EVENT_NAME'] = 'schedule'
        observed = self.run_batch()
        self.assertEqual([entry[0]['channel_ids'] for entry in observed], [['2', '3'], ['2', '3']])
        self.assertEqual(observed[0][1], {'max_pages': 5})

    def test_schedule_ignores_invalid_subset_and_malformed_request(self):
        os.environ['GITHUB_EVENT_NAME'] = 'schedule'
        for content in [json.dumps({'channel_ids': ['99']}), 'not JSON']:
            self.request_path.write_text(content)
            with self.subTest(content=content):
                observed = self.run_batch()
                self.assertEqual(observed[0][0]['channel_ids'], ['2', '3'])


if __name__ == '__main__':
    unittest.main()
