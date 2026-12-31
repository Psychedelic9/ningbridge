"""Local tests with synthetic inputs. No network, credentials or system services."""
import base64
import contextlib
import datetime as dt
import importlib.util
import io
import json
from pathlib import Path
import sys
import tempfile
import tomllib
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
import cache_clients
import check_mac

spec = importlib.util.spec_from_file_location('quota', ROOT / 'deploy' / 'quota.py')
quota = importlib.util.module_from_spec(spec)
spec.loader.exec_module(quota)


class QuotaTests(unittest.TestCase):
    def test_cycle_edges_and_zone(self):
        for day, year, month in [(1, 2024, 1), (3, 2024, 3), (28, 2025, 3)]:
            with self.subTest(day=day, year=year, month=month), \
                    patch.object(quota, 'RESET_DAY', day), \
                    patch.object(quota, 'RESET_TIME', dt.time(9, 30)):
                edge = dt.datetime(year, month, day, 9, 30, tzinfo=quota.ZONE)
                previous = edge.replace(day=1) - dt.timedelta(days=1)
                self.assertEqual(quota.cycle_at(edge - dt.timedelta(microseconds=1)),
                                 previous.strftime('%Y-%m'))
                self.assertEqual(quota.cycle_at(edge.astimezone(dt.timezone.utc)),
                                 edge.strftime('%Y-%m'))
                self.assertEqual(quota.reset_label(), f'day {day:02d} 09:30:00 +08:00')

    def test_unknown_time_rejected(self):
        with self.assertRaises(ValueError):
            quota.cycle_at(dt.datetime(2024, 1, 1))
        with patch.object(quota, 'RESET_DAY', 0), self.assertRaises(ValueError):
            quota.cycle_at(dt.datetime.now(quota.ZONE))

    def test_thresholds_and_reserve(self):
        self.assertLess(0, quota.WARN)
        self.assertLess(quota.WARN, quota.HARD)
        for used, state in [(quota.WARN-1, 'normal'), (quota.WARN, 'warning'),
                            (quota.HARD-1, 'warning'), (quota.HARD, 'blocked'),
                            (quota.HARD+1, 'blocked')]:
            ledger = quota.ledger('2024-01', used, True)
            self.assertEqual(ledger['state'], state)
            self.assertEqual(ledger['reserved_until'], min(used+quota.RESERVE, quota.HARD))
            self.assertEqual(ledger['accounted_bytes'], min(used, quota.HARD))

    def test_state_integrity(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(quota, 'ROOT', Path(tmp)), \
                patch.object(quota, 'month', return_value='2024-05'):
            state = Path(tmp) / quota.STATE
            entry = quota.ledger('2024-05', 191, True)
            state.write_text(json.dumps(entry), encoding='utf-8')
            self.assertEqual(quota.load(), entry)
            for key, value in [('accounted_bytes', -1), ('reserved_until', 5),
                               ('month', '2025-01'), ('state', 'blocked'),
                               ('stop_bytes', quota.HARD+5)]:
                state.write_text(json.dumps({**entry, key: value}), encoding='utf-8')
                with self.subTest(key=key), self.assertRaises(RuntimeError):
                    quota.load()


def sample_pair():
    cfg = tomllib.loads((ROOT/'easytier'/'device.toml.example').read_text(encoding='utf-8'))
    identity = cfg['network_identity']
    identity['network_secret'] = 'synthetic-test-' * 4
    public = base64.b64encode(bytes(range(32))).decode('ascii')
    for peer in cfg['peer']:
        peer['peer_public_key'] = public
    rd = json.loads((ROOT/'rustdesk'/'server.json.example').read_text(encoding='utf-8'))
    rd['key'] = public
    encoded = base64.urlsafe_b64encode(json.dumps(rd).encode()).decode()[::-1]
    return cfg, encoded


class ClientTests(unittest.TestCase):
    def test_templates(self):
        discovery = tomllib.loads((ROOT/'easytier'/'discovery.toml.example').read_text(encoding='utf-8'))
        self.assertTrue(discovery['flags']['no_tun'])
        self.assertTrue(discovery['flags']['disable_relay_data'])
        cfg, token = sample_pair()
        self.assertEqual(discovery['network_identity']['network_name'],
                         cfg['network_identity']['network_name'])
        check_mac.validate_pair(cfg, token)

    def test_profile_mismatches(self):
        for mutation in (
            lambda c: c['flags'].update(p2p_only=False),
            lambda c: c['flags'].update(enable_exit_node=True),
            lambda c: c['secure_mode'].update(local_private_key='unexpected'),
            lambda c: c['peer'][0].update(uri='tcp://example.invalid:11010'),
            lambda c: c.update(ipv4='192.0.2.3/24'),
            lambda c: c.update(proxy_network=['0.0.0.0/0']),
        ):
            cfg, token = sample_pair()
            mutation(cfg)
            with self.assertRaises(ValueError):
                check_mac.validate_pair(cfg, token)

    def test_package_selection(self):
        for target in ('intel', 'apple-silicon', 'android'):
            items = cache_clients.select_packages(target)
            self.assertEqual(len(items), 2)
            for base, _, name, size, digest in items:
                self.assertTrue(base.startswith('https://github.com/'))
                self.assertTrue(name.endswith('.apk' if target == 'android' else '.dmg'))
                self.assertGreater(size, 0)
                self.assertRegex(digest, r'^[0-9a-f]{64}$')
        self.assertEqual(len(cache_clients.select_packages('mac')), 4)

    def test_failed_check_does_not_echo_input(self):
        marker = 'deliberately_invalid_private_input'
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp)/'Mac.toml').write_text(marker, encoding='utf-8')
            out = io.StringIO()
            with patch.object(sys, 'argv', ['check_mac.py', tmp]), \
                    contextlib.redirect_stderr(out), contextlib.redirect_stdout(out):
                self.assertEqual(check_mac.main(), 1)
            self.assertNotIn(tmp, out.getvalue())
            self.assertNotIn(marker, out.getvalue())


if __name__ == '__main__':
    unittest.main()
