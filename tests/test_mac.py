"""Offline macOS and USB regressions. Never run the installer or open a socket."""
import base64
import contextlib
from datetime import datetime
import io
import json
import os
from pathlib import Path
import plistlib
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
from test_offline import sample_pair
import cache_clients
import check_android
import check_mac
import check_mac_scope
import desktop_probe
import mac_guard
import mac_recovery
import mac_rustdesk
import mac_service
import mac_status
import transfer_check
import verify_rustdesk


def example():
    cfg, token = sample_pair()
    cfg['ipv4'] = '10.203.85.12/24'
    return cfg, check_mac.validate_pair(cfg, token)


def encoded(text):
    return base64.urlsafe_b64encode(text.encode('ascii')).decode()[::-1]


class PrivateInputTests(unittest.TestCase):
    def test_strict_pair(self):
        for change in (
            lambda c: c['network_identity'].update(private_key='unexpected'),
            lambda c: c['flags'].update(lazy_p2p=True),
            lambda c: c['peer'][0].update(proxy='untrusted'),
            lambda c: c['secure_mode'].update(extra=True),
            lambda c: c.update(listeners=['http://example.invalid']),
            lambda c: c.update(listeners=['tcp://0.0.0.0:11010'] * 2),
            lambda c: c.update(hostname=['not a name']),
        ):
            cfg, token = sample_pair()
            change(cfg)
            with self.assertRaises(ValueError):
                check_mac.validate_pair(cfg, token)

    def test_import_rejects_duplicate_and_nonliteral(self):
        cfg, rd = example()
        duplicate = '{"key":"ambiguous",' + json.dumps(rd)[1:]
        for data in (duplicate, json.dumps({**rd, 'api': None}),
                     json.dumps({**rd, 'host': 'example.invalid', 'relay': 'example.invalid'})):
            with self.assertRaises(ValueError):
                check_mac.validate_pair(cfg, encoded(data))

    def test_links_and_oversize(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            (folder / 'source').write_bytes(b'a' * 65537)
            with self.assertRaises(ValueError):
                check_mac.input_bytes(folder, 'source')
            if os.name != 'nt':
                (folder / 'source').write_bytes(b'small')
                (folder / 'link').symlink_to('source')
                with self.assertRaises(ValueError):
                    check_mac.input_bytes(folder, 'link')

    def test_no_silent_address_guess_for_other_plans(self):
        cfg, _ = example()
        self.assertEqual(desktop_probe.addresses(cfg)['Windows'], '10.203.85.11')
        cfg['ipv4'] = '10.203.85.3/24'
        with self.assertRaises(ValueError):
            desktop_probe.addresses(cfg)


class ProfileTests(unittest.TestCase):
    @unittest.skipIf(os.name == 'nt', 'POSIX modes')
    def test_first_run_only(self):
        _, rd = example()
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp) / 'preferences'
            mac_rustdesk.new_profile(folder, rd)
            target = folder / mac_rustdesk.PROFILE
            self.assertEqual(target.stat().st_mode & 0o777, 0o600)
            self.assertTrue(all(mac_rustdesk.audit(folder, rd).values()))
            original = target.read_bytes()
            with self.assertRaises(ValueError):
                mac_rustdesk.new_profile(folder, {**rd, 'host': '192.0.2.23'})
            self.assertEqual(target.read_bytes(), original)
            for key in ('direct-server', 'force-always-relay', 'enable-terminal'):
                target.write_bytes(original.replace(f'{key} = "N"'.encode(), f'{key} = "Y"'.encode()))
                self.assertFalse(all(mac_rustdesk.audit(folder, rd).values()))
            enabled = original.replace(b'direct-server = "N"', b'direct-server = "Y"')
            target.write_bytes(enabled)
            self.assertTrue(mac_rustdesk.audit(folder, rd)[mac_rustdesk.DIRECT_PORT])
            target.write_bytes(enabled.replace(b'21118', b'21119'))
            self.assertFalse(mac_rustdesk.audit(folder, rd)[mac_rustdesk.DIRECT_PORT])
            target.write_bytes(b'socks = {proxy="example.invalid"}\n' + original)
            self.assertFalse(all(mac_rustdesk.audit(folder, rd).values()))

    @unittest.skipIf(os.name == 'nt', 'POSIX modes')
    def test_untrusted_profile_destination(self):
        _, rd = example()
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            (folder / 'actual').mkdir(mode=0o700)
            (folder / 'linked').symlink_to('actual', target_is_directory=True)
            with self.assertRaises(ValueError):
                mac_rustdesk.new_profile(folder / 'linked', rd)
            (folder / 'actual').chmod(0o755)
            with self.assertRaises(ValueError):
                mac_rustdesk.new_profile(folder / 'actual', rd)
            self.assertFalse(list((folder / 'actual').iterdir()))

    def test_prevent_credential_and_profile_echo(self):
        cfg, rd = example()
        data = mac_rustdesk.profile_bytes(rd)
        self.assertNotIn(cfg['network_identity']['network_secret'].encode(), data)
        self.assertNotIn(b'\npassword = ', data)
        self.assertIn(b'direct-server = "N"', data)
        self.assertIn(b'approve-mode = "password"', data)
        self.assertIn(b'verification-method = "use-permanent-password"', data)

    def test_daemon_has_no_user_payload_or_public_management_port(self):
        job = mac_service.launch_job()
        self.assertTrue(job['KeepAlive'] and job['RunAtLoad'])
        args = job['ProgramArguments']
        self.assertEqual(args[args.index('--rpc-portal')+1], '127.0.0.1:15888')
        self.assertEqual(args[args.index('--rpc-portal-whitelist')+1], '127.0.0.1/32')
        self.assertEqual(args[args.index('--accept-dns')+1], 'false')
        self.assertIn('--disable-env-parsing', args)
        self.assertNotIn('--network-secret', args)
        self.assertNotIn('/Users/', str(job))
        self.assertEqual(plistlib.loads(plistlib.dumps(job)), job)

    @unittest.skipIf(os.name == 'nt', 'shell syntax check only')
    def test_quoted_installer_syntax_and_scope(self):
        cfg, rd = example()
        commands = [mac_service.install_command(Path("/tmp/空 间/a'b/Mac.toml"), 'b' * 64)]
        with tempfile.TemporaryDirectory() as temp:
            commands.append(mac_guard.stage(Path(temp), cfg))
        guard = commands[-1]
        self.assertLess(guard.rindex('shasum -a 256'), guard.index('/bin/sh "$base/direct.sh"'))
        self.assertLess(guard.index('/bin/sh "$base/direct.sh"'), guard.index('\nln '))
        self.assertLess(guard.index('\nln '), guard.index('launchctl bootstrap'))
        for command in commands:
            self.assertNotIn(rd['host'], command)
            self.assertNotIn(rd['key'], command)
            self.assertNotIn(cfg['ipv4'].split('/')[0], command)
            self.assertNotIn(cfg['network_identity']['network_secret'], command)
            self.assertNotIn('pfctl -f /etc/pf.conf', command)
            self.assertNotIn('launchctl bootout', command)
            subprocess.run(['/bin/sh', '-n'], input=command, text=True, check=True)

    def test_guard_enforces_exclusive_port_and_sources(self):
        cfg, _ = example()
        lines = mac_guard.rules(cfg).decode('ascii').splitlines()
        self.assertEqual(lines[0], 'table <nbtrusted> const { 10.203.85.11, 10.203.85.13 }')
        self.assertEqual(len(lines), 5)
        for line in lines[1:]:
            self.assertTrue(line.startswith('block drop in quick '))
            self.assertTrue(line.endswith('port = 21118'))
        self.assertIn('inet6', lines[1])
        self.assertIn('to ! 10.203.85.12', lines[2])
        self.assertIn('from ! <nbtrusted>', lines[3])
        self.assertIn('urpf-failed', lines[4])
        script = mac_guard.SCRIPT.read_text(encoding='utf-8')
        self.assertNotIn('pfctl -d', script)
        self.assertNotIn('pfctl -F', script)
        self.assertIn('pfctl -q -a "$anchor" -f "$rules"', script)
        self.assertNotIn('10.203.', str(mac_guard.job()))

    def test_active_filter_check_only_reads_expected_rules_and_two_peers(self):
        cfg, _ = example()
        peers = desktop_probe.addresses(cfg)
        active = mac_guard.rules(cfg).decode().split('\n', 1)[1]
        reply = active + '---trusted---\n  ' + peers['Android'] + '\n  ' + peers['Windows'] + '\n'
        with patch.object(mac_guard, 'authorize', return_value=reply) as auth:
            mac_guard.verify_active(cfg)
        reordered = '\n'.join(reversed(active.splitlines())) + '\n' + reply[len(active):]
        with patch.object(mac_guard, 'authorize', return_value=reordered):
            mac_guard.verify_active(cfg)
        script = auth.call_args.args[0]
        self.assertIn('pfctl -s info', script)
        self.assertIn('-T show', script)
        self.assertNotIn(peers['Mac'], script)
        for flag in ('-F', '-f', '-E', '-d', '-T add', '-T delete'):
            self.assertNotIn(' ' + flag + ' ', script)
        for bad in (reply.replace('21118', '21119'), reply.replace(peers['Windows'], peers['Android']),
                    reply + '192.0.2.8\n', reply.split('---')[0], reply.replace('urpf-failed', 'any'),
                    'pass quick all\n' + reply, active.splitlines()[0] + '\n' + reply):
            with patch.object(mac_guard, 'authorize', return_value=bad), self.assertRaises(ValueError):
                mac_guard.verify_active(cfg)


class ProbeTests(unittest.TestCase):
    def test_usb_diagnosis_respects_active_android_profile(self):
        snapshot = b'  User 0: installed=true stopped=true\n  User 10: installed=true stopped=false\n'
        adb = Mock(side_effect=[b'0\n', snapshot])
        self.assertIn('EasyTier stopped', check_android.vpn_hint(adb))
        for entry in adb.call_args_list:
            self.assertNotIn('start', entry.args)
        for adb in (Mock(side_effect=[b'10\n', snapshot]), Mock(side_effect=OSError('private marker'))):
            message = check_android.vpn_hint(adb)
            self.assertIn('VPN permission', message)
            self.assertNotIn('private marker', message)
            self.assertNotIn('stopped', message)

    def test_waits_for_stable_mobile_transport(self):
        peers = desktop_probe.addresses(example()[0])
        fields = verify_rustdesk.field(1, b'abc') + verify_rustdesk.field(2, b'123')
        adb = Mock(return_value=verify_rustdesk.frame(verify_rustdesk.field(9, fields)))
        with patch.object(check_android, 'link', side_effect=[
                ValueError('switching'), 'WIFI', 'CELLULAR', 'WIFI', 'CELLULAR', 'CELLULAR']), \
                patch.object(check_android.time, 'sleep'):
            self.assertEqual(check_android.wait_for_greeting(adb, peers, 'Mac', 30, 'CELLULAR'), 'CELLULAR')
        self.assertEqual(adb.call_count, 2)
        self.assertTrue(all(c.args[-2:] == (peers['Mac'], '21118') for c in adb.call_args_list))

    def test_no_probe_on_wrong_bearer_or_missing_tunnel(self):
        peers = desktop_probe.addresses(example()[0])
        adb = Mock()
        for state in ('WIFI', 'unknown', ValueError('no VPN')):
            with patch.object(check_android, 'link', side_effect=[state]), \
                    contextlib.redirect_stdout(io.StringIO()), self.assertRaises(ValueError):
                check_android.wait_for_greeting(adb, peers, 'Mac', 0, 'CELLULAR')
        with patch.object(check_android, 'link', return_value='unknown'), \
                contextlib.redirect_stdout(io.StringIO()), self.assertRaises(ValueError):
            check_android.wait_for_greeting(adb, peers, 'Mac', 0)
        adb.assert_not_called()

    def test_retries_are_bounded(self):
        peers = desktop_probe.addresses(example()[0])
        adb = Mock(return_value=b'')
        with patch.object(check_android, 'link', return_value='CELLULAR'), \
                patch.object(check_android.time, 'sleep'), \
                contextlib.redirect_stdout(io.StringIO()), self.assertRaises(ValueError):
            check_android.wait_for_greeting(adb, peers, 'Mac', 60, 'CELLULAR')
        self.assertEqual(adb.call_count, 5)

    def test_android_intent_is_routed_only_to_rustdesk(self):
        for files, path in ((False, 'connect'), (True, 'file-transfer')):
            adb = Mock(side_effect=[check_android.RD.encode() + b'/.MainActivity', b'Starting: Intent'])
            check_android.open_session(adb, '10.203.85.12', files)
            actual = adb.call_args.args
            self.assertEqual(actual[:2], ('am', 'start'))
            self.assertIn(f'rustdesk://{path}/10.203.85.12:21118', actual)
            self.assertEqual(actual[-2:], ('-p', check_android.RD))
        adb = Mock(return_value=b'other.' + check_android.RD.encode() + b'/.MainActivity')
        with self.assertRaises(ValueError):
            check_android.open_session(adb, '10.203.85.12')
        self.assertEqual(adb.call_count, 1)

    def test_power_evidence_excludes_assertions_and_dark_wakes(self):
        events = """2025-01-01 09:00:00 +0800 Sleep    Entering Sleep state due to 'Idle'
2025-01-01 09:01:00 +0800 DarkWake DarkWake from Deep Idle
2025-01-01 09:02:00 +0800 Assertions    Created PreventUserIdleSystemSleep
2025-01-01 09:03:00 +0800 Wake    DarkWake to FullWake from Deep Idle
"""
        self.assertEqual(mac_recovery.power_events(events, 0), ['Sleep', 'Wake'])
        after = datetime.fromisoformat('2025-01-01T09:01:00+08:00').timestamp()
        self.assertEqual(mac_recovery.power_events(events, after), ['Wake'])

    def test_proxy_connections_do_not_confuse_id_or_unrelated_port(self):
        proxy = 'HTTPPort : 9080\nHTTPProxy : 127.0.0.1\nSOCKSPort : 1080\nSOCKSProxy : 192.0.2.2'
        for addr in ('127.0.0.1:9080', '[::1]:9080', '192.0.2.2:1080'):
            self.assertTrue(mac_status.proxy_connection(proxy, 'n127.0.0.1:55555->' + addr))
        for addr in ('127.0.0.1:90801', '192.0.2.2:21116', '10.203.85.11:21118'):
            self.assertFalse(mac_status.proxy_connection(proxy, 'n127.0.0.1:55555->' + addr))

    def test_exact_remote_socket_only(self):
        self.assertTrue(mac_status.remote_socket('n192.0.2.1:3456->192.0.2.3:21117', '192.0.2.3', 21117))
        for pair in ('192.0.2.3:21117->192.0.2.1:3456', '192.0.2.1:3456->192.0.2.3:211170',
                     '192.0.2.1:3456->192.0.2.3:21116'):
            self.assertFalse(mac_status.remote_socket(pair, '192.0.2.3', 21117))

    def test_outer_path_uses_real_subnet_mask(self):
        config = ('inet 192.168.1.128 netmask 0xfffffe00 broadcast 192.168.1.255\n'
                  'inet6 fe80::a%en1 prefixlen 64 scopeid 0x5\n'
                  'inet6 2001:db8:cafe::a prefixlen 64')
        for addr in ('192.168.0.33', '192.168.1.59', '2001:db8:cafe::b', 'fe80::b'):
            self.assertEqual(mac_status.path_kind(addr, config), 'same subnet')
        self.assertEqual(mac_status.path_kind('192.168.2.33', config), 'other non-public endpoint')
        self.assertEqual(mac_status.path_kind('2001:db8:beef::b', config), 'other non-public endpoint')

    def test_path_totals_hide_endpoints_and_reject_handoffs(self):
        a = ('same subnet', 'en0', '192.168.1.4', 'a')
        b = ('same subnet', 'en0', '192.168.1.4', 'b')
        c = ('public endpoint', 'en0', '192.0.2.1', 'c')
        before = {a: (500, 100), b: (30, 40), c: (7, 2)}
        after = {a: (510, 140), b: (41, 52), c: (13, 2)}
        self.assertEqual(mac_status.traffic_delta(before, after),
                         {'same subnet': (21, 52), 'public endpoint': (6, 0)})
        for bad in ({a: (510, 140)}, {**after, a: (0, 5)}, {**after, c: (55, 1)}):
            with self.assertRaises(ValueError):
                mac_status.traffic_delta(before, bad)

    def test_recovery_observer_only_reports_known_inbound_direction(self):
        peers = desktop_probe.addresses(example()[0])
        sockets = ('n10.203.85.12:21118->10.203.85.13:50121\n'
                   'n10.203.85.12:50121->10.203.85.11:21118\n')
        with patch.object(mac_recovery, 'output', return_value=sockets), \
                patch.object(mac_recovery, 'locked', return_value=True), \
                patch.object(mac_recovery, 'service_running', return_value=True), \
                patch.object(mac_recovery, 'tunnel_matches', return_value=True), \
                patch.object(mac_recovery, 'installed', return_value=True):
            state = mac_recovery.observe(peers)
            self.assertTrue(state['locked'])
            self.assertEqual(state['incoming_tcp'], ['Android'])
            self.assertNotIn('10.203.', str(state))

    def test_greeting_strict_lengths(self):
        fields = verify_rustdesk.field(1, b'abc') + verify_rustdesk.field(2, b'123')
        good = verify_rustdesk.frame(verify_rustdesk.field(9, fields))
        self.assertTrue(desktop_probe.is_greeting(good))
        for length in range(len(good)):
            self.assertFalse(desktop_probe.is_greeting(good[:length]))
        for bad in (b'\xff'*100, good.replace(b'\x12', b'\x13'), good[:-4] + b'\x7f123',
                    verify_rustdesk.frame(verify_rustdesk.field(10, fields))):
            self.assertFalse(desktop_probe.is_greeting(bad))

    def test_vpn_needs_one_live_record(self):
        line = ('NetworkAgentInfo InterfaceName: tun0 LinkAddresses: [10.203.85.13/24] '
                'Routes: 10.203.85.0/24 Transports: WIFI|VPN Owner: com.kkrainbow.easytier')
        self.assertEqual(check_android.vpn_link(line, '10.203.85.13'), 'WIFI')
        for bad in (line.replace('Owner: ', 'Owner: other.'), line + '\n' + line,
                    line.replace('.13/', '.21/'), line.replace('.0/24', '.0/28'),
                    line.replace('Routes:', 'Other:'), line + ' DISCONNECTED',
                    line.replace('LinkAddresses:', 'History:'),
                    line.replace('NetworkAgentInfo', 'History')):
            with self.assertRaises(ValueError):
                check_android.vpn_link(bad, '10.203.85.13')
        for path in ('WIFI|CELLULAR|VPN', 'VPN', 'WIFI'):
            self.assertEqual(check_android.vpn_link(
                line.replace('WIFI|VPN', path) + ' VPN', '10.203.85.13'), 'unknown')

    def test_wifi_ignores_routing_prefix_and_mobile(self):
        text = ('NetworkAgentInfo InterfaceName: wlan0 LinkAddresses: [192.168.1.7/24] '
                'Routes: 192.168.1.0/24 Transports: WIFI Capabilities: NOT_VPN\n'
                'NetworkAgentInfo InterfaceName: tun0 LinkAddresses: [192.168.1.8/24] '
                'Transports: WIFI|VPN Owner: com.kkrainbow.easytier')
        self.assertEqual(check_mac_scope.wifi_peers(text, '192.168.1.6'), {'192.168.1.7'})
        with self.assertRaises(ValueError):
            check_mac_scope.wifi_peers(text, '192.168.2.1')

    def test_route_and_secure_session_must_both_match(self):
        address = '10.203.85.11'
        row = dict(cidr=address+'/24', cost='p2p', id='7', lat_ms='8.50', loss_rate='0.1%')
        conn = dict(secure_auth_level='NetworkSecretConfirmed', tunnel={
            'remote_addr': {'url': 'tcp://192.0.2.20:11010'},
            'resolved_remote_addr': {'url': 'tcp://192.0.2.30:11010'}})
        details = [dict(route={'peer_id': 7}, peer={'conns': [conn]})]
        with patch.object(mac_status, 'interface', return_value='en1') as route:
            self.assertEqual(mac_status.direct_link(address, [row], details), (8.5, 0.1))
            route.assert_called_once_with('192.0.2.30')
            for bad in ([], [row, row], [{**row, 'cost': 'relay'}], [{**row, 'id': '9'}]):
                with self.assertRaises(ValueError):
                    mac_status.direct_link(address, bad, details)
        with patch.object(mac_status, 'interface', return_value='utun9'):
            with self.assertRaises(ValueError):
                mac_status.direct_link(address, [row], details)
        conn['secure_auth_level'] = 'Unknown'
        with self.assertRaises(ValueError):
            mac_status.direct_link(address, [row], details)

    def test_overlay_requires_local_mac_address(self):
        with patch.object(mac_status, 'interface', return_value='utun5'), \
                patch.object(mac_status, 'output', return_value='inet 10.203.85.120'):
            self.assertFalse(mac_status.tunnel_matches('10.203.85.11', '10.203.85.12'))

    def test_failed_live_check_redacts_errors(self):
        stderr = io.StringIO()
        with patch.object(mac_status, 'live', side_effect=ValueError('secret_marker')), \
                contextlib.redirect_stderr(stderr), patch.object(sys, 'argv', ['tool', '/not/a/real/profile']):
            self.assertEqual(mac_status.main(), 1)
        self.assertNotIn('secret_marker', stderr.getvalue())
        self.assertNotIn('/not/a/real/profile', stderr.getvalue())

    def test_mac_cli_is_optional_and_separate(self):
        self.assertEqual(set(cache_clients.mac_cli), {'intel', 'apple-silicon'})
        for chip, item in cache_clients.mac_cli.items():
            self.assertTrue(item[2].endswith('-v2.7.2.zip'))
            self.assertRegex(item[4], r'^[a-f0-9]{64}$')
            self.assertEqual(len(cache_clients.select_packages(chip)), 2)


class TransferTests(unittest.TestCase):
    def test_detect_overwrite_corruption_and_self_copy(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp) / 'roundtrip'
            name, _ = transfer_check.create(folder, 1)
            original, back = folder / 'outbox' / name, folder / 'return' / name
            with self.assertRaises(FileExistsError):
                transfer_check.create(folder, 1)
            with self.assertRaises(FileNotFoundError):
                transfer_check.verify(folder)
            shutil.copyfile(original, back)
            self.assertEqual(transfer_check.verify(folder), 1048576)
            with back.open('r+b') as f:
                first = f.read(1)[0]
                f.seek(0)
                f.write(bytes([first ^ 1]))
            with self.assertRaises(ValueError):
                transfer_check.verify(folder)
            back.unlink()
            os.link(original, back)
            with self.assertRaises(ValueError):
                transfer_check.verify(folder)

    def test_reject_unbounded_relay_sample(self):
        for size in (0, 2**24):
            with self.assertRaises(ValueError):
                verify_rustdesk.check_relay('example.invalid', 'unused', size)


if __name__ == '__main__':
    unittest.main()
