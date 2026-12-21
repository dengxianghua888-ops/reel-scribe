"""A historical commit receipt is not a new observation of the Work head."""
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'runtime'))
import tool_groups as groups  # noqa: E402


class ReplayBaseTest(unittest.TestCase):
    def test_replay_preserves_the_newer_known_base(self):
        store = 'work'

        def receipt(outcome, version):
            return {'outcome': outcome, 'new_version': version, 'readback': {'status': 'verified'}}

        for route in ('explicit_commit', 'commit_after_propose'):
            with self.subTest(route=route):
                session = SimpleNamespace(seen={store: 'initial'}, store=lambda *_: store,
                                          lease=lambda *_: 'lease', tools=None)
                replies = [receipt('committed', 'A'), receipt('committed', 'B'), receipt('replayed', 'A')]
                with (patch.object(groups.channel, 'commit', side_effect=replies),
                      patch.object(groups.channel, 'propose', return_value={'outcome': 'proposed'}),
                      patch.object(groups.channel, 'stored_intent', return_value=None),
                      patch.object(groups, '_receipt_view', side_effect=lambda result: result),
                      patch.object(groups, '_with_preference', side_effect=lambda _, view, *args: view)):
                    for index, edit_id in enumerate(('edit-a', 'edit-b', 'edit-a')):
                        if route == 'explicit_commit':
                            actual = groups.edit_commit(session, {'edit_id': edit_id})
                        else:
                            actual = groups._submit(session, store, {'edit_id': edit_id}, True)
                        self.assertEqual(actual, replies[index])
                self.assertEqual(groups.Session.base_version(session, store), 'B')
